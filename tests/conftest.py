"""Every test runs with a private HOME, CODEX_HOME and git config, so no test can write to the real
~/.claude, ~/.codex or ~/.agents. (Module-level constants computed at import time, such as build.SYNCED,
may still name the real home; they're only read, never written, by the tests.)"""
import pytest


@pytest.fixture(autouse=True)
def isolated_home(tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("isolated-home")
    monkeypatch.setenv("HOME", str(home))
    for name in ("CHIEF_HOME", "CLAUDE_CONFIG_DIR", "OPENCODE_CONFIG_DIR", "XDG_CONFIG_HOME",
                 "XDG_STATE_HOME", "GROK_HOME", "CLAUDE_CODE_PLUGIN_DIRS", "JAIL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / ".gitconfig"))
    return home
