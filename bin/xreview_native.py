"""Private, disk-backed handoff between xreview and the local T3 controller."""

import argparse
from contextlib import contextmanager
import json
import os
import importlib.util
from pathlib import Path
import re
import stat
import sys
import tempfile
import time
import uuid


_platform_path = Path(__file__).resolve().with_name("skills_platform.py")
platform = sys.modules.get("_claude_skills_platform")
if platform is None or Path(platform.__file__) != _platform_path:
    _platform_spec = importlib.util.spec_from_file_location("_claude_skills_platform", _platform_path)
    platform = importlib.util.module_from_spec(_platform_spec)
    _platform_spec.loader.exec_module(platform)
    sys.modules[_platform_spec.name] = platform


MAX_RECORD_BYTES = 4 * 1024 * 1024
MAX_RESULT_BYTES = 512 * 1024
REQUEST_ID = re.compile(r"[a-f0-9]{32}")
REVIEWERS = frozenset({"claude", "codex", "agy"})
LEGACY_REVIEWERS = REVIEWERS | {"grok"}  # older spools can still hold finished Grok requests
TERMINAL_STATUSES = frozenset({"completed", "failed", "unavailable"})
FILE_FLAGS = 0 if platform.WINDOWS else os.O_NOFOLLOW | os.O_NONBLOCK


def _request_name(request_id):
    if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
        raise ValueError("invalid native review request ID")
    return f"{request_id}.json"


def _open_record(directory, name, flags):
    if platform.WINDOWS:
        return platform.open_file(directory, name, flags, private=True)
    return os.open(name, flags | FILE_FLAGS, 0o600, dir_fd=directory)


def _validate_file(fd):
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.geteuid() or info.st_nlink != 1):
        raise ValueError("native review spool file must be private and owned by the current user")


def _load_object(stream, limit):
    payload = stream.read(limit + 1)
    if len(payload) > limit:
        raise ValueError("native review data exceeds the size limit")
    try:
        obj = json.loads(payload)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("invalid native review JSON") from exc
    if not isinstance(obj, dict):
        raise ValueError("native review data must be a JSON object")
    return obj


def _optional_text(record, key, max_length=4096):
    value = record.get(key)
    if key in record and (not isinstance(value, str) or not value.strip() or len(value) > max_length):
        raise ValueError(f"invalid native review {key}")
    return value


class NativeSpool:
    def __init__(self, path):
        self.path = Path(path).absolute()
        self._identity = None
        with self._directory() as directory:
            if platform.WINDOWS:
                self._identity = platform.directory_identity(directory)
            else:
                info = os.fstat(directory)
                self._identity = (info.st_dev, info.st_ino)

    @contextmanager
    def _directory(self):
        if platform.WINDOWS:
            with platform.open_directory(self.path, private=True, write=True) as directory:
                if self._identity is not None and self._identity != platform.directory_identity(directory):
                    raise ValueError("native review spool directory has been replaced")
                yield directory
            return
        fd = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if stat.S_IMODE(info.st_mode) != 0o700 or info.st_uid != os.geteuid():
                raise ValueError("native review spool directory must be mode 0700 and owned by the current user")
            if self._identity is not None and self._identity != (info.st_dev, info.st_ino):
                raise ValueError("native review spool directory has been replaced")
            yield fd
        finally:
            os.close(fd)

    @contextmanager
    def _locked(self):
        with self._directory() as directory:
            lock = _open_record(directory, ".lock", os.O_RDWR | os.O_CREAT)
            try:
                if not platform.WINDOWS:
                    _validate_file(lock)
                platform.lock(lock)
                yield directory
            finally:
                os.close(lock)

    @staticmethod
    def _read(directory, request_id):
        name = _request_name(request_id)
        fd = _open_record(directory, name, os.O_RDONLY)
        with os.fdopen(fd, "rb") as stream:
            if not platform.WINDOWS:
                _validate_file(stream.fileno())
            record = _load_object(stream, MAX_RECORD_BYTES)
        state = record.get("state")
        text_fields = ("reviewer", "model", "effort", "prompt", "reviewSnapshotPath")
        if (record.get("id") != request_id or state not in ("pending", "claimed", "running", "terminal")
                or not all(isinstance(record.get(key), str) for key in text_fields)
                or record["reviewer"] not in LEGACY_REVIEWERS
                or any(type(record.get(key)) is not int for key in ("deadlineUnixMs", "passDeadlineUnixMs"))
                or type(record.get("reviewTimeoutMs", 1)) is not int or record.get("reviewTimeoutMs", 1) <= 0):
            raise ValueError("invalid native review spool record")
        if state == "terminal":
            result = record.get("result")
            status = result.get("status") if isinstance(result, dict) else None
            if (not isinstance(status, str) or status not in TERMINAL_STATUSES
                    or not isinstance(result.get("body"), str)
                    or type(result.get("quota", False)) is not bool):
                raise ValueError("invalid native review terminal record")
        return record

    @staticmethod
    def _write(directory, record):
        payload = json.dumps(record, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode()
        if len(payload) > MAX_RECORD_BYTES:
            raise ValueError("native review record exceeds the size limit")
        name = _request_name(record["id"])
        if platform.WINDOWS:
            with platform.staging_file(directory, name) as stream:
                stream.write(payload)
            return
        temporary = f".{uuid.uuid4().hex}.tmp"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | FILE_FLAGS, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
            os.fsync(directory)
        finally:
            try:
                os.unlink(temporary, dir_fd=directory)
            except FileNotFoundError:
                pass

    def publish(self, request):
        required = {"id", "reviewer", "model", "effort", "prompt", "reviewSnapshotPath", "deadlineUnixMs", "passDeadlineUnixMs"}
        if not isinstance(request, dict) or required - request.keys() or request.keys() - required - {"snapshotId", "replaces", "reviewTimeoutMs"}:
            raise ValueError("invalid fields in native review request")
        request_id = request["id"]
        _request_name(request_id)
        for key in ("reviewer", "model", "effort", "reviewSnapshotPath", "snapshotId"):
            _optional_text(request, key)
        if request["reviewer"] not in REVIEWERS or not Path(request["reviewSnapshotPath"]).is_absolute():
            raise ValueError("invalid native reviewer or snapshot path")
        if "replaces" in request and (_optional_text(request, "replaces") not in LEGACY_REVIEWERS - {request["reviewer"]}):
            raise ValueError("invalid replaced reviewer")
        if not isinstance(request["prompt"], str) or not request["prompt"].strip():
            raise ValueError("native review prompt must be nonempty")
        for key in ("deadlineUnixMs", "passDeadlineUnixMs", "reviewTimeoutMs"):
            if key in request and (type(request[key]) is not int or request[key] <= 0):
                raise ValueError(f"invalid native review {key}")
        with self._locked() as directory:
            try:
                self._read(directory, request_id)
            except FileNotFoundError:
                self._write(directory, {**request, "state": "pending"})
            else:
                raise ValueError("native review request already exists")

    def reserve(self):
        """Give one review pass exclusive use of this spool."""
        with self._locked() as directory:
            try:
                fd = _open_record(directory, ".owner", os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            except FileExistsError as exc:
                raise ValueError("native review spool was already reserved by a pass") from exc
            try:
                if platform.WINDOWS:
                    os.fsync(fd)
            finally:
                os.close(fd)
            if not platform.WINDOWS:
                os.fsync(directory)

    def read(self, request_id):
        with self._locked() as directory:
            return self._read(directory, request_id)

    def records(self):
        with self._locked() as directory:
            entries = platform.list_directory(directory) if platform.WINDOWS else os.listdir(directory)
            ids = sorted(name[:-5] for name in entries
                         if name.endswith(".json") and REQUEST_ID.fullmatch(name[:-5]))
            return [self._read(directory, request_id) for request_id in ids]

    def _expire_pending(self, directory, record):
        record = {**record, "state": "terminal", "expiredBeforeClaim": True, "result": {
            "status": "failed", "body": "Native review expired before a T3 controller claimed it.",
        }}
        self._write(directory, record)
        return record

    def expire(self, request_id):
        """Close unclaimed work. A possibly dispatched task must settle separately."""
        with self._locked() as directory:
            record = self._read(directory, request_id)
            return self._expire_pending(directory, record) if record["state"] == "pending" else record

    @staticmethod
    def _restart_deadline(record):
        # A slow controller must not spend the reviewer's time, so each stage gets the full limit.
        if "reviewTimeoutMs" in record:
            record["deadlineUnixMs"] = min(time.time_ns() // 1_000_000 + record["reviewTimeoutMs"],
                                           record["passDeadlineUnixMs"])

    def claim(self, request_id):
        with self._locked() as directory:
            record = self._read(directory, request_id)
            if record["state"] != "pending":
                raise ValueError("native review request is no longer pending")
            deadline = min(record["deadlineUnixMs"], record["passDeadlineUnixMs"])
            if time.time_ns() // 1_000_000 >= deadline:
                self._expire_pending(directory, record)
                raise ValueError("native review request deadline expired")
            record["state"] = "claimed"
            self._restart_deadline(record)
            self._write(directory, record)
            return record

    def record_task(self, request_id, task):
        task = {key: value for key, value in task.items() if key != "link" or value is not None}
        if task.keys() - {"taskId", "link"} or not _optional_text(task, "taskId"):
            raise ValueError("native review task requires a task ID")
        _optional_text(task, "link")
        with self._locked() as directory:
            record = self._read(directory, request_id)
            if record["state"] not in {"claimed", "running"}:
                raise ValueError("native review request is not claimed or running")
            for key, value in task.items():
                if key in record and record[key] != value:
                    raise ValueError(f"native review {key} differs from the recorded task")
            if record["state"] == "claimed":
                self._restart_deadline(record)
            record.update(task, state="running")
            self._write(directory, record)
            return record

    def submit(self, request_id, result):
        result = {key: value for key, value in result.items()
                  if value is not None or key not in {"link", "executedModel", "taskId"}}
        if result.keys() - {"status", "body", "quota", "taskId", "link", "executedModel"}:
            raise ValueError("invalid fields in native review result")
        status = result.get("status")
        if not isinstance(status, str) or status not in TERMINAL_STATUSES:
            raise ValueError("invalid native review terminal status")
        body = result.get("body")
        if not isinstance(body, str) or len(body.encode("utf-8", errors="replace")) > MAX_RESULT_BYTES:
            raise ValueError("invalid native review result body")
        if "quota" in result and type(result["quota"]) is not bool:
            raise ValueError("invalid native review quota flag")
        for key in ("taskId", "link", "executedModel"):
            _optional_text(result, key)
        with self._locked() as directory:
            record = self._read(directory, request_id)
            if record["state"] not in {"claimed", "running", "terminal"}:
                raise ValueError("native review has not been claimed")
            identity = {}
            for key in ("taskId", "link"):
                if key in record and key in result and record[key] != result[key]:
                    raise ValueError(f"native review {key} differs from the recorded task")
                if key in result or key in record:
                    identity[key] = result[key] if key in result else record[key]
            if status != "unavailable" and "taskId" not in identity and record["state"] != "terminal":
                raise ValueError(f"a {status} native review requires a task ID")
            if status == "unavailable" and "taskId" in identity:
                raise ValueError("a started native review cannot be marked unavailable")
            result = {**result, **identity}
            if record["state"] == "terminal":
                if record.get("result") != result:
                    raise ValueError("native review already has a different terminal result")
                return record
            record.update(identity, state="terminal", result=result)
            self._write(directory, record)
            return record


def command(argv):
    action = argv[0]
    parser = argparse.ArgumentParser(prog=f"xreview {action}")
    if action == "native-create":
        parser.add_argument("--temp", action="store_true", help="create the private spool under the temporary directory")
    else:
        parser.add_argument("spool", type=Path)
    if action not in {"native-create", "native-status"}:
        parser.add_argument("request_id")
    args = parser.parse_args(argv[1:])
    try:
        if action == "native-create":
            identity = platform.user_identity() if platform.WINDOWS else os.geteuid()
            temp = Path(tempfile.gettempdir())
            home = Path.home()
            if platform.WINDOWS:
                temp, home = temp.resolve(), home.resolve()
            parent = (temp / f"xreview-native-{identity}" if args.temp
                      else home / ".local/state/xreview/native")
            if platform.WINDOWS:
                platform.private_mkdir(parent)
                print(platform.private_tempdir(parent, "pass-"))
            else:
                parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                NativeSpool(parent)
                print(tempfile.mkdtemp(prefix="pass-", dir=parent))
            return 0
        spool = NativeSpool(args.spool)
        if action == "native-status":
            result = [
                {key: value for key, value in record.items() if key not in {"prompt", "result"}}
                for record in spool.records()
            ]
        elif action == "native-request":
            result = spool.read(args.request_id)
        elif action == "native-claim":
            result = spool.claim(args.request_id)
        elif action == "native-task":
            result = spool.record_task(args.request_id, _load_object(sys.stdin.buffer, MAX_RESULT_BYTES))
        else:
            result = spool.submit(args.request_id, _load_object(sys.stdin.buffer, MAX_RESULT_BYTES))
            if result["result"]["status"] == "failed":
                print(f"XREVIEW-NEXT this reviewer did not finish. Stay in this turn. Run `xreview native-status {args.spool}`, "
                      "claim the replacement request if one appears, and post the failure in this thread.", file=sys.stderr)
    except (OSError, ValueError) as exc:
        print(f"xreview: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
    return 0
