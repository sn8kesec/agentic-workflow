"""Every test runs with a private HOME, CODEX_HOME and git config, so no test can write to the real
~/.claude, ~/.codex or ~/.agents. (Module-level constants computed at import time, such as build.SYNCED,
may still name the real home; they're only read, never written, by the tests.)"""
import os
import sys

import pytest


def profile_env(home):
    if sys.platform != "win32":
        return {"HOME": str(home)}
    drive, tail = os.path.splitdrive(home)
    return {
        "HOME": str(home), "USERPROFILE": str(home), "HOMEDRIVE": drive, "HOMEPATH": tail,
        "LOCALAPPDATA": str(home / "AppData/Local"), "APPDATA": str(home / "AppData/Roaming"),
    }


@pytest.fixture(scope="session")
def windows_subprocess_python(tmp_path_factory):
    if sys.platform == "win32":
        from windows_test_support import disposable_interpreter
        return disposable_interpreter(tmp_path_factory.mktemp("isolated-windows-python"))
    return None


@pytest.fixture(autouse=True)
def isolated_home(tmp_path_factory, monkeypatch, windows_subprocess_python):
    home = tmp_path_factory.mktemp("isolated-home")
    for key, value in profile_env(home).items():
        monkeypatch.setenv(key, value)
    for name in ("CHIEF_HOME", "CLAUDE_CONFIG_DIR", "OPENCODE_CONFIG_DIR", "XDG_CONFIG_HOME",
                 "XDG_STATE_HOME", "GROK_HOME", "CLAUDE_CODE_PLUGIN_DIRS", "CLAUDE_EFFORT", "JAIL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / ".gitconfig"))
    if windows_subprocess_python is not None:
        monkeypatch.setenv("PYTHONUTF8", "1")
        import winreg
        from windows_test_support import REGISTRY_FIXTURE
        monkeypatch.setattr(sys, "executable", str(windows_subprocess_python))
        with monkeypatch.context() as registry:
            for name in ("OpenKey", "QueryValueEx", "SetValueEx"):
                registry.setattr(winreg, name, getattr(winreg, name))
            exec(REGISTRY_FIXTURE, {})
            yield home
        return
    yield home
