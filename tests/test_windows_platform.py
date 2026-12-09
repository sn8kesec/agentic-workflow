"""Native Windows behavior that POSIX fixtures cannot exercise."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

MODULE = Path(__file__).resolve().parents[1] / "bin/skills_platform.py"
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows handles and ACLs")


@pytest.fixture
def platform():
    spec = importlib.util.spec_from_file_location("windows_platform_test", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_saved_python_command_executes_in_windows_powershell(platform, tmp_path):
    from windows_test_support import disposable_interpreter

    directory = tmp_path / "Zoë's ‘工具’‚‛"
    executable = disposable_interpreter(directory)
    script = directory / "O'Reilly’s probe.py"
    script.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\nsys.exit(7)\n", encoding="utf-8")
    args = ["--vendor", "claude", "‘李’'‚‛"]
    command = platform.python_command(script, *args, executable=executable).split()
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run([str(powershell), *command[1:]], capture_output=True, timeout=30)
    assert result.returncode == 7, result.stderr
    assert json.loads(result.stdout) == args


def test_byte_range_locks_ignore_the_stream_position(platform, tmp_path):
    path = tmp_path / "lock"
    script = f"""
import runpy, sys
p = runpy.run_path({str(MODULE)!r})
with open(sys.argv[1], "r+b") as f:
    f.seek(30)
    try:
        p["lock"](f, blocking=sys.argv[2] == "wait")
    except BlockingIOError:
        sys.exit(7)
    print("locked", flush=True)
"""
    with path.open("w+b") as stream:
        platform.lock(stream)
        args = [sys.executable, "-c", script, str(path)]
        blocked = subprocess.run([*args, "now"], capture_output=True, timeout=5)
        assert blocked.returncode == 7, blocked.stderr
        waiter = subprocess.Popen([*args, "wait"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            with pytest.raises(subprocess.TimeoutExpired):
                waiter.wait(timeout=0.25)
            stream.seek(20)
            platform.unlock(stream)
            output, error = waiter.communicate(timeout=5)
            assert waiter.returncode == 0, error
            assert output.splitlines() == [b"locked"]
        finally:
            if waiter.poll() is None:
                waiter.kill()
            waiter.communicate(timeout=5)


def test_private_acl_is_created_and_existing_broad_acl_is_refused(platform, tmp_path):
    folder = tmp_path / "private"
    platform.private_mkdir(folder)
    with platform.open_directory(folder, private=True):
        pass
    with platform.open_directory(folder, private=True, write=True) as directory:
        with platform.staging_file(directory, "record", mode="w") as stream:
            stream.write("données")
    assert platform.private_read(folder / "record") == "données"
    public = tmp_path / "default-acl"
    public.mkdir()
    with pytest.raises(PermissionError, match="only to the current user"):
        with platform.open_directory(public, private=True):
            pass
    (folder / "inherited.txt").write_text("ordinary", encoding="utf-8")
    with pytest.raises(PermissionError):
        platform.private_read(folder / "inherited.txt")


def test_open_directory_anchors_child_operations(platform, tmp_path):
    private = tmp_path / "case"
    platform.private_mkdir(private)
    with platform.open_directory(private, private=True, write=True) as directory:
        with pytest.raises(OSError):
            private.rename(tmp_path / "moved")
        fd = platform.open_file(directory, "held", os.O_WRONLY | os.O_CREAT, private=True)
        with os.fdopen(fd, "wb") as stream:
            stream.write(b"safe")
        assert "held" in platform.list_directory(directory)
    assert (private / "held").read_bytes() == b"safe"


def test_junction_fallback_stale_target_and_safe_removal(platform, tmp_path, monkeypatch):
    def missing_privilege(*args, **kwargs):
        error = OSError("no symlink privilege")
        error.winerror = 1314
        raise error

    monkeypatch.setattr(Path, "symlink_to", missing_privilege)
    target = tmp_path / "données"
    target.mkdir()
    (target / "kept").write_bytes(b"untouched")
    mount = tmp_path / "mount"
    platform.create_directory_link(tmp_path, mount.name, target)
    assert mount.is_junction()
    assert platform.link_target(mount) == target
    assert (mount / "kept").read_bytes() == b"untouched"
    with pytest.raises(OSError, match="changed while installing"):
        platform.remove_link(mount, tmp_path / "other")
    with pytest.raises(OSError):
        with platform.open_directory(mount):
            pass
    platform.remove_link(mount, target)
    assert not mount.exists() and (target / "kept").exists()
    platform.create_directory_link(tmp_path, mount.name, target)
    (target / "kept").unlink()
    target.rmdir()
    assert platform.link_target(mount) == target
    platform.remove_link(mount, target)
    assert not mount.is_junction()


def test_native_launcher_preserves_arguments_and_streams(platform, tmp_path):
    directory = tmp_path / "tools 測 🦊"
    directory.mkdir()
    script = directory / "tool"
    script.write_text(
        "import json, sys; print(json.dumps(sys.argv[1:])); "
        "sys.stderr.buffer.write(sys.stdin.buffer.read()); sys.exit(17)\n", encoding="utf-8"
    )
    launcher = directory / "tool.exe"
    data = platform.xreview_launcher(script)
    assert platform.is_xreview_launcher(data)
    assert platform.xreview_launcher(script) == data
    launcher.write_bytes(data)
    args = ["--brief", "tea&cake", "", '--literal="quotes"', "a|b", "^%", "space 測 🦊", r"back\slash"]
    input_data = "native data 測\n".encode("utf-8")
    result = subprocess.run([str(launcher), *args], cwd=tmp_path, input=input_data, capture_output=True, timeout=10)
    assert result.returncode == 17, result.stderr
    assert json.loads(result.stdout) == args
    assert result.stderr == input_data


def test_job_ends_grandchild_after_immediate_child_has_exited(platform, tmp_path):
    record = tmp_path / "grandchild"
    child = (
        "import pathlib, subprocess, sys;"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']);"
        "pathlib.Path(sys.argv[1]).write_text(str(p.pid), encoding='utf-8')"
    )
    job = platform.JobProcess([sys.executable, "-c", child, str(record)],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        assert job.wait(timeout=5) == 0
        pid = int(record.read_text(encoding="utf-8"))
        assert platform.pid_exists(pid)
        with pytest.raises(subprocess.TimeoutExpired):
            job.communicate(timeout=0.2)
        job.kill()
        job.communicate(timeout=5)
        deadline = time.monotonic() + 5
        while platform.pid_exists(pid) and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not platform.pid_exists(pid)
    finally:
        job.close()
