"""Native Windows behavior that POSIX fixtures cannot exercise."""
import importlib.util
import json
import os
import shutil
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


@pytest.mark.parametrize("shell", ["bash", "cmd", "powershell"])
def test_saved_python_command_executes_in_windows_shell(platform, tmp_path, shell):
    from windows_test_support import disposable_interpreter

    directory = tmp_path / "Zoë's ‘工具’‚‛"
    executable = disposable_interpreter(directory)
    script = directory / "O'Reilly’s probe.py"
    script.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\nsys.exit(7)\n", encoding="utf-8")
    args = ["--vendor", "claude", "‘李’'‚‛"]
    command = platform.python_command(script, *args, executable=executable)
    if shell == "bash":
        git = Path(platform.executable_words(["git"])[0])
        git_root = git.parent.parent
        candidates = [git_root / "bin/bash.exe", git_root / "usr/bin/bash.exe", git_root / "usr/bin/sh.exe"]
        if os.environ.get("ProgramFiles"):
            candidates.append(Path(os.environ["ProgramFiles"]) / "Git/bin/bash.exe")
        bash = next((str(path) for path in candidates if path.is_file()), shutil.which("bash.exe"))
        if bash is None or bash.casefold().endswith(r"system32\bash.exe"):
            pytest.skip("Git for Windows Bash is unavailable")
        argv = [bash, "-c", command]
    elif shell == "cmd":
        argv = [str(Path(platform.system_powershell()).parents[2] / "cmd.exe"), "/d", "/c", command]
    else:
        script = command + "\nexit $LASTEXITCODE"
        argv = [platform.system_powershell(), "-NoProfile", "-Command", script]
    result = subprocess.run(argv, capture_output=True, timeout=30)
    assert result.returncode == 7, result.stderr
    assert json.loads(result.stdout) == args


def test_git_resolution_ignores_the_current_directory(platform, tmp_path, monkeypatch):
    trusted = tmp_path / "bin"
    trusted.mkdir()
    (tmp_path / "git.exe").touch()
    (trusted / "git.exe").touch()
    monkeypatch.chdir(tmp_path)
    argv = platform.executable_words(["git", "--version"], env={"PATH": os.pathsep.join((".", str(trusted)))})
    assert argv == [str(trusted / "git.exe"), "--version"]


def test_npm_reviewer_matches_windows_command_case(platform, tmp_path):
    launcher = tmp_path / "CODEX.CMD"
    launcher.touch()
    node = tmp_path / "node.exe"
    node.touch()
    package = tmp_path / "node_modules/@openai/codex"
    entry = package / "bin/codex.js"
    entry.parent.mkdir(parents=True)
    entry.touch()
    (package / "package.json").write_text(json.dumps({
        "name": "@openai/codex", "bin": {"codex": "bin/codex.js"},
    }), encoding="utf-8")
    assert platform.executable_words([launcher, "--version"]) == [str(node), str(entry), "--version"]


def _elevated():
    import ctypes
    return sys.platform == "win32" and bool(ctypes.windll.shell32.IsUserAnAdmin())


@pytest.mark.skipif(_elevated(), reason="elevated installs are not supported yet; a follow-up PR fixes replacement file ownership")
@pytest.mark.parametrize("junction", [False, True])
def test_settings_replacement_keeps_protected_acl(platform, tmp_path, monkeypatch, junction):
    import runpy

    root = MODULE.parents[1]
    atomic_write = runpy.run_path(str(root / "bin/install"))["atomic_write"]
    replace_atomic = runpy.run_path(str(root / "extras/tui-statusline/install.py"))["replace_atomic"]
    folder = tmp_path / "private"
    platform.private_mkdir(folder)
    physical = folder
    if junction:
        def missing_privilege(*args, **kwargs):
            error = OSError("no symlink privilege")
            error.winerror = 1314
            raise error

        monkeypatch.setattr(Path, "symlink_to", missing_privilege)
        folder = tmp_path / "settings-link"
        platform.create_directory_link(tmp_path, folder.name, physical)
        assert folder.is_junction()
    for name, write in (("settings", lambda path: atomic_write(path, "old", "new")),
                        ("statusline", lambda path: replace_atomic(path, "new"))):
        path = folder / name
        with platform.open_directory(physical, private=True, write=True) as directory:
            with platform.staging_file(directory, name, mode="w") as stream:
                stream.write("old")
        write(path)
        assert platform.private_read(physical / name) == "new"


@pytest.mark.parametrize("unprotected_descriptor", [False, True])
def test_settings_replacement_keeps_file_acl_under_broader_parent(
    platform, tmp_path, monkeypatch, unprotected_descriptor,
):
    import ctypes
    import runpy

    def powershell(path, script):
        result = subprocess.run(
            [platform.system_powershell(), "-NoProfile", "-NonInteractive", "-Command",
             "$ErrorActionPreference = 'Stop'\n" + script],
            # A PSModulePath inherited from PowerShell 7 stops Windows PowerShell from loading Get-Acl.
            env={**{k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}, "ACL_TEST_PATH": str(path)},
            capture_output=True, timeout=30, check=True,
        )
        return result.stdout

    def acl(path):
        return json.loads(powershell(path, """
            $acl = Get-Acl -LiteralPath $env:ACL_TEST_PATH
            $rules = $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])
            ConvertTo-Json -Compress -InputObject @($rules | ForEach-Object {
                "$($_.IdentityReference.Value) $($_.FileSystemRights) $($_.AccessControlType)"
            })
        """))

    target_folder = tmp_path / "target"
    platform.private_mkdir(target_folder)
    settings = target_folder / "settings"
    settings.write_text("old", encoding="utf-8")
    original = acl(settings)
    assert original and not any(entry.startswith("S-1-1-0 ") for entry in original)

    descriptor = platform.Ptr()
    sddl = f"D:P(A;OICI;FA;;;{platform.user_identity()})(A;OIIO;FR;;;WD)"
    platform._check(platform.advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, 1, ctypes.byref(descriptor), None,
    ))
    try:
        # SetFileSecurityW changes the folder's ACL without propagating it to existing files.
        set_security = platform._bind(platform.advapi, "SetFileSecurityW", platform.w.BOOL,
                                      platform.w.LPCWSTR, platform.w.DWORD, platform.Ptr)
        platform._check(set_security(str(target_folder), 4, descriptor))
    finally:
        platform.kernel.LocalFree(descriptor)

    sibling = target_folder / "ordinary"
    sibling.touch()
    assert any(entry.startswith("S-1-1-0 ") for entry in acl(sibling))
    assert acl(settings) == original

    atomic_write = runpy.run_path(str(MODULE.parents[1] / "bin/install"))["atomic_write"]
    if unprotected_descriptor:
        # Windows can protect a file when the parent no longer matches. Supply an
        # unprotected copy of the same ACL to exercise replacement in that case.
        get_security = platform.advapi.GetSecurityInfo
        set_control = platform._bind(platform.advapi, "SetSecurityDescriptorControl", platform.w.BOOL,
                                     platform.Ptr, platform.w.USHORT, platform.w.USHORT)

        def get_unprotected(*args):
            status = get_security(*args)
            if status == 0 and args[2] == 4:
                returned = ctypes.cast(args[-1], ctypes.POINTER(platform.Ptr)).contents
                platform._check(set_control(returned, 0x1000, 0))
            return status

        monkeypatch.setattr(platform.advapi, "GetSecurityInfo", get_unprotected)
        monkeypatch.setitem(atomic_write.__globals__, "platform", platform)

    fd, staged = platform.stage_settings_file(settings)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            assert acl(staged) == original
            stream.write("new")
    finally:
        Path(staged).unlink()

    atomic_write(settings, "old", "new")
    assert settings.read_text(encoding="utf-8") == "new"
    assert acl(settings) == original
    backup = settings.with_name("settings.claude-skills-backup")
    assert backup.read_text(encoding="utf-8") == "old"
    assert acl(backup) == original


def test_reviewer_pipe_signals_eof_after_read_error(platform):
    from types import SimpleNamespace

    class ClosedPipe:
        def read(self, size):
            raise OSError("pipe closed")

    pipes = platform.ReviewPipes(SimpleNamespace(stdout=ClosedPipe()), None)
    pipes._receive()
    assert pipes.select(0)
    assert pipes.read(1) == b""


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
        platform.private_mkdir(mount / "private")
    private = target / "private"
    platform.private_mkdir(private)
    with platform.open_directory(private, private=True, write=True) as directory:
        with platform.staging_file(directory, "record", mode="w") as stream:
            stream.write("données")
    assert platform.private_read(target / "private/record") == "données"
    with pytest.raises(OSError):
        with platform.open_directory(mount, private=True):
            pass
    (target / "private/record").unlink()
    (target / "private").rmdir()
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
