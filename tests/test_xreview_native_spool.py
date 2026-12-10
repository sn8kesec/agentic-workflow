"""Regression coverage for the native reviewer handoff protocol."""

from concurrent.futures import ThreadPoolExecutor
import importlib.util
import os
import sys
from pathlib import Path
import time

import pytest


spec = importlib.util.spec_from_file_location(
    "xreview_native", Path(__file__).resolve().parents[1] / "bin" / "xreview_native.py",
)
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)
REQUEST_ID = "a" * 32


@pytest.fixture
def spool(tmp_path):
    directory = tmp_path / "spool"
    if sys.platform == "win32":
        native.platform.private_mkdir(directory)
    else:
        directory.mkdir(mode=0o700)
    return native.NativeSpool(directory)


def request(*, after=30_000):
    now = time.time_ns() // 1_000_000
    return {
        "id": REQUEST_ID,
        "reviewer": "claude",
        "model": "claude-opus-5-5",
        "effort": "medium",
        "prompt": "Review the pinned snapshot.",
        "reviewSnapshotPath": str(Path.cwd().anchor + "snapshot/workspace"),
        "deadlineUnixMs": now + after,
        "passDeadlineUnixMs": now + 60_000,
    }


def test_only_one_controller_can_claim(spool):
    spool.publish(request())

    def attempt():
        try:
            return spool.claim(REQUEST_ID)["state"]
        except ValueError:
            return "already claimed"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: attempt(), range(2)))
    assert sorted(results) == ["already claimed", "claimed"]
    assert spool.expire(REQUEST_ID)["state"] == "claimed"
    assert spool.read(REQUEST_ID)["state"] == "claimed"


def test_spool_can_only_be_reserved_once(spool):
    spool.reserve()
    with pytest.raises(ValueError, match="already reserved"):
        native.NativeSpool(spool.path).reserve()


def test_expired_pending_request_cannot_start(spool):
    spool.publish(request(after=-1))
    with pytest.raises(ValueError, match="deadline expired"):
        spool.claim(REQUEST_ID)
    assert spool.read(REQUEST_ID)["result"]["status"] == "failed"


def test_claim_and_launch_restart_the_reviewer_limit(spool, monkeypatch):
    now = [1_000_000]
    monkeypatch.setattr(native.time, "time_ns", lambda: now[0] * 1_000_000)
    published = {**request(), "reviewTimeoutMs": 420_000, "deadlineUnixMs": 1_420_000, "passDeadlineUnixMs": 1_900_000}
    spool.publish(published)
    now[0] = 1_350_000
    assert spool.claim(REQUEST_ID)["deadlineUnixMs"] == 1_770_000
    now[0] = 1_400_000
    task = {"taskId": "native-task"}
    assert spool.record_task(REQUEST_ID, task)["deadlineUnixMs"] == 1_820_000
    now[0] = 1_450_000
    assert spool.record_task(REQUEST_ID, task)["deadlineUnixMs"] == 1_820_000


def test_restarted_limit_stops_at_the_pass_deadline(spool):
    published = {**request(), "reviewTimeoutMs": 420_000}
    spool.publish(published)
    assert spool.claim(REQUEST_ID)["deadlineUnixMs"] == published["passDeadlineUnixMs"]


def test_success_is_bound_to_one_native_task_and_first_result(spool):
    spool.publish(request())
    spool.claim(REQUEST_ID)
    result = {"status": "completed", "body": "Review body", "executedModel": "claude-opus-5-5"}
    with pytest.raises(ValueError, match="requires a task ID"):
        spool.submit(REQUEST_ID, result)
    task = {"taskId": "native-task-185", "link": "t3-thread://v2/project/task"}
    assert spool.record_task(REQUEST_ID, task)["state"] == "running"
    assert spool.expire(REQUEST_ID)["state"] == "running"
    with pytest.raises(ValueError, match="differs from the recorded task"):
        spool.submit(REQUEST_ID, {**result, "taskId": "other-task"})
    saved = spool.submit(REQUEST_ID, result)
    assert saved["result"] == {**result, **task}
    assert spool.submit(REQUEST_ID, result) == saved
    with pytest.raises(ValueError, match="different terminal result"):
        spool.submit(REQUEST_ID, {**result, "body": "Conflicting result"})


def test_prelaunch_unavailability_cannot_follow_task_creation(spool):
    spool.publish(request())
    unavailable = {"status": "unavailable", "body": "Provider has no subscription"}
    with pytest.raises(ValueError, match="has not been claimed"):
        spool.submit(REQUEST_ID, unavailable)
    spool.claim(REQUEST_ID)
    spool.record_task(REQUEST_ID, {"taskId": "accepted-task"})
    with pytest.raises(ValueError, match="started native review"):
        spool.submit(REQUEST_ID, unavailable)


def test_request_is_immutable_and_can_record_missing_capacity(spool):
    published = request()
    spool.publish(published)
    with pytest.raises(ValueError, match="already exists"):
        spool.publish({**published, "prompt": "Different prompt"})
    spool.claim(REQUEST_ID)
    unavailable = {"status": "unavailable", "body": "Provider not offered"}
    spool.submit(REQUEST_ID, unavailable)
    assert spool.records() == [{**published, "state": "terminal", "result": unavailable}]


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_spool_rejects_symlink_directory_and_foreign_modes(spool, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(spool.path, target_is_directory=True)
    with pytest.raises(OSError):
        native.NativeSpool(link)
    spool.path.chmod(0o755)
    with pytest.raises(ValueError, match="0700"):
        spool.records()


def test_active_spool_rejects_replaced_directory(spool, tmp_path):
    spool.publish(request())
    spool.path.rename(tmp_path / "original")
    if sys.platform == "win32":
        native.platform.private_mkdir(spool.path)
    else:
        spool.path.mkdir(mode=0o700)
    with pytest.raises(ValueError, match="replaced"):
        spool.claim(REQUEST_ID)


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_spool_rejects_symlink_and_hardlinked_records(spool, tmp_path):
    filename = spool.path / f"{REQUEST_ID}.json"
    spool.publish(request())
    victim = tmp_path / "private-outside.json"
    os.link(filename, victim)
    with pytest.raises(ValueError, match="private"):
        spool.read(REQUEST_ID)
    filename.unlink()
    filename.symlink_to(victim)
    with pytest.raises(OSError):
        spool.read(REQUEST_ID)
    with pytest.raises(ValueError, match="invalid native review request ID"):
        spool.read("../private-outside")


@pytest.mark.skipif(sys.platform == "win32", reason="changes POSIX ownership mode bits")
def test_native_create_temp_uses_private_parent(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(native.tempfile, "tempdir", str(tmp_path))
    assert native.command(["native-create", "--temp"]) == 0
    spool = native.NativeSpool(capsys.readouterr().out.strip())
    assert spool.path.parent.parent == tmp_path
    native.NativeSpool(spool.path.parent)
    spool.path.parent.chmod(0o755)
    assert native.command(["native-create", "--temp"]) == 1
    assert "mode 0700" in capsys.readouterr().err
