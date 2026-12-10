"""bin/install (Codex links, session-start hooks, clone checks) and bin/refresh."""
import base64, hashlib, importlib.machinery, importlib.util, json, os, re, shutil, subprocess, sys
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
import pytest
from conftest import profile_env
from windows_test_support import set_profile

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture
def inst(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.delenv("OPENCODE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    tools = os.environ["PATH"] if sys.platform == "win32" else "/usr/bin:/bin"
    monkeypatch.setenv("PATH", os.pathsep.join((str(home / ".local/bin"), tools)))
    m = load(f"inst_{tmp_path.name}", ROOT / "bin/install")
    monkeypatch.setattr(m, "HOME", home)
    monkeypatch.setattr(m, "REQUIRE_INSTALL_CLONE", False)
    monkeypatch.setattr(m, "TARGETS", [home / ".claude/CLAUDE.md", home / ".codex/AGENTS.md"])
    monkeypatch.setattr(m, "SHELL_FILES", [])
    return m, home


def is_skill_link(path):
    return path.is_symlink() or (sys.platform == "win32" and path.is_junction())


def remove_skill_link(path):
    if sys.platform == "win32" and path.is_junction():
        path.rmdir()
    else:
        path.unlink()


def skill_names():
    return sorted(p.name for p in (ROOT / "plugins/my-skills/skills").iterdir() if (p / "SKILL.md").is_file())


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_codex_links_every_skill_and_cleans_up_stale_ones(inst):
    m, home = inst
    agents = home / ".agents/skills"
    agents.mkdir(parents=True)
    (agents / "gone").symlink_to(f"{ROOT}/plugins/my-skills/skills/gone")  # ours, no longer in the repo
    (agents / "proj").symlink_to("/elsewhere/plugins/my-skills/skills/proj")  # another project's: not ours
    (agents / "xr").symlink_to(f"{ROOT}/plugins/my-skills/skills/cross-review")  # the user's alias: not ours
    (agents / "mine").mkdir()  # the user's own skill
    other = agents / skill_names()[0]
    other.symlink_to("/somewhere/else")  # not ours: must be left alone
    m.main(["--apply"])
    for name in skill_names()[1:]:
        assert os.readlink(agents / name) == str(ROOT / "plugins/my-skills/skills" / name)
    assert not (agents / "gone").is_symlink() and (agents / "mine").is_dir()
    assert os.readlink(agents / "proj") == "/elsewhere/plugins/my-skills/skills/proj"
    assert os.readlink(agents / "xr") == f"{ROOT}/plugins/my-skills/skills/cross-review"
    assert os.readlink(other) == "/somewhere/else"


def test_claude_hook_is_merged_into_settings_and_idempotent(inst):
    m, home = inst
    settings = home / ".claude/settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"env": {"A": "1"}, "hooks": {"SessionStart": [
        {"hooks": [{"type": "command", "command": "echo mine"}]},
        {"hooks": [{"type": "command", "command": m.refresh_command()}]},
        {"hooks": [{"type": "command", "command": "~/.claude-skills/bin/refresh && ~/bin/session-audit"}]}]}}))
    m.main(["--apply"])
    data = json.loads(settings.read_text())
    cmds = [h["command"] for g in data["hooks"]["SessionStart"] for h in g["hooks"]]
    assert data["env"] == {"A": "1"} and "echo mine" in cmds
    assert cmds.count(m.refresh_command()) == 1
    assert "~/.claude-skills/bin/refresh && ~/bin/session-audit" in cmds  # the user's compound hook survives
    before = settings.read_text()
    m.main(["--apply"])
    assert settings.read_text() == before


def test_plan_review_opt_out_survives_install(inst, monkeypatch):
    m, home = inst
    profile = home / "alternate"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(profile))
    settings = [home / ".claude/settings.json", profile / "settings.json"]
    assert m.main(["--apply"]) == 0
    for path in settings:
        data = json.loads(path.read_text())
        data["hooks"]["PreToolUse"].append({"matcher": "Bash", "hooks": [{"type": "command", "command": "echo mine"}]})
        path.write_text(json.dumps(data))
    assert m.main(["--disable-plan-review"]) == 0
    assert not m.plan_review_opt_out(home).exists()
    assert m.main(["--disable-plan-review", "--apply"]) == 0
    assert m.main(["--apply"]) == 0
    for path in settings:
        data = json.loads(path.read_text())
        assert len(data["hooks"]["SessionStart"]) == 1
        assert [g["matcher"] for g in data["hooks"]["PreToolUse"]] == ["Bash"]
    assert m.main(["--enable-plan-review", "--apply"]) == 0
    assert not m.plan_review_opt_out(home).exists()
    for path in settings:
        data = json.loads(path.read_text())
        assert [g["matcher"] for g in data["hooks"]["PreToolUse"]] == ["Bash", "ExitPlanMode"]




def test_windows_saved_commands_quote_paths_and_replace_old_commands(inst, monkeypatch):
    m, home = inst
    monkeypatch.setattr(m, "platform", SimpleNamespace(**{**vars(m.platform), "WINDOWS": True}))
    if sys.platform != "win32":
        from tempfile import mkstemp

        monkeypatch.setattr(m.platform, "stage_settings_file", lambda path: mkstemp(dir=path.parent), raising=False)

        def executable_words(words):
            found = shutil.which(words[0])
            if not found:
                raise FileNotFoundError(words[0])
            return [found, *words[1:]]

        monkeypatch.setattr(m.platform, "executable_words", executable_words, raising=False)
    executable = r"C:\Program Files\Zoë's ‘Python’‚‛\python.exe"
    monkeypatch.setattr(m.sys, "executable", executable)
    home = home / "李's ‘Profile’‚‛"
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))

    def check_command(command, script, *args):
        prefix, payload = command.rsplit(" -NoProfile -EncodedCommand ", 1)
        assert prefix == PureWindowsPath(m.platform.system_powershell()).as_posix()
        code = base64.b64decode(payload).decode("utf-16-le")
        assert r"$s.FileName='C:\Program Files\Zoë''s ‘‘Python’’‚‚‛‛\python.exe';" in code
        argument_line = subprocess.list2cmdline(["-X", "utf8", str(script), *args])
        escaped = (argument_line.replace("'", "''").replace("‘", "‘‘").replace("’", "’’")
                   .replace("‚", "‚‚").replace("‛", "‛‛"))
        assert f"$s.Arguments='{escaped}';" in code
        assert m.platform.is_python_command(command, script, *args)
        assert not m.platform.is_python_command(command, script.with_name("other"), *args)
        old_code = code.replace("‘‘", "‘").replace("’’", "’").replace("‚‚", "‚").replace("‛‛", "‛")
        old_payload = base64.b64encode(old_code.encode("utf-16-le")).decode("ascii")
        return f"powershell.exe -NoProfile -EncodedCommand {old_payload}"

    changes, refused = m.plan_statusline(home)
    assert not refused
    for _, apply in changes:
        apply()
    claude = home / ".claude/settings.json"
    data = json.loads(claude.read_text(encoding="utf-8"))
    status = data["statusLine"]["command"]
    runner = home / ".local/share/tui-statusline/statusline.py"
    data["statusLine"]["command"] = check_command(status, runner, "--vendor", "claude")
    claude.write_text(json.dumps(data), encoding="utf-8")
    changes, refused = m.plan_statusline(home)
    assert not refused
    for _, apply in changes:
        apply()
    data = json.loads(claude.read_text(encoding="utf-8"))
    assert data["statusLine"]["command"] == status

    monkeypatch.setattr(m, "ROOT", home / "O'Reilly’s 工具")
    refresh = m.refresh_command()
    review = m.plan_review_command()
    legacy_refresh = check_command(refresh, m.ROOT / "bin/refresh")
    legacy_review = check_command(review, m.ROOT / "bin/plan-review-hook")
    data["hooks"] = {
        "SessionStart": [{"hooks": [{"type": "command", "command": legacy_refresh}]}],
        "PreToolUse": [{"matcher": "ExitPlanMode", "hooks": [{"type": "command", "command": legacy_review}]}],
    }
    claude.write_text(json.dumps(data), encoding="utf-8")
    changes, refused = m.plan_claude_hook(home)
    assert not refused
    for _, apply in changes:
        apply()
    updated = json.loads(claude.read_text(encoding="utf-8"))
    for event, wanted in (("SessionStart", refresh), ("PreToolUse", review)):
        assert [h["command"] for g in updated["hooks"][event] for h in g["hooks"]] == [wanted]

    config = home / ".codex/config.toml"
    changes, refused = m.plan_codex_hook(home)
    assert len(changes) == 1 and not refused
    for _, apply in changes:
        apply()
    installed = config.read_text(encoding="utf-8")
    assert f"command = {json.dumps(refresh)}" in installed
    config.write_text(installed.replace(json.dumps(refresh), json.dumps(legacy_refresh)), encoding="utf-8")
    changes, refused = m.plan_codex_hook(home)
    assert len(changes) == 1 and not refused
    for _, apply in changes:
        apply()
    assert config.read_text(encoding="utf-8") == installed
    if sys.version_info >= (3, 11):
        unmanaged = m.without_toml_block(installed)
        unmanaged += f"\n[[hooks.SessionStart.hooks]]\ncommand = {json.dumps(legacy_refresh)}\n"
        config.write_text(unmanaged, encoding="utf-8")
        changes, refused = m.plan_codex_hook(home)
        assert refused
        assert not any("install the Codex" in description for description, _ in changes)


def test_local_claude_plugin_uses_install_clone_and_keeps_existing_plugins(inst, monkeypatch):
    m, home = inst
    monkeypatch.delenv("CLAUDE_CODE_PLUGIN_DIRS", raising=False)
    other = home / "other-profile"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(other))
    for directory in (other, home / ".claude"):
        directory.mkdir(parents=True)
        (directory / "settings.json").write_text(json.dumps({"env": {"CLAUDE_CODE_PLUGIN_DIRS": f" /other {os.pathsep}{os.pathsep} "}}), encoding="utf-8")
    assert m.main(["--apply", "--local-claude-plugin"]) == 0
    for directory in (other, home / ".claude"):
        settings = json.loads((directory / "settings.json").read_text())
        assert settings["env"]["CLAUDE_CODE_PLUGIN_DIRS"].split(os.pathsep) == [
            "/other", str(ROOT / "plugins/my-skills"),
        ]
    assert m.plan_claude_hook(home, local_plugin=True) == ([], [])
    assert m.plan_claude_hook(home) == ([], [])


def test_refresh_repairs_only_opted_in_claude_profiles_and_account_mode_persists(inst, monkeypatch):
    m, home = inst
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    key = "CLAUDE_CODE_PLUGIN_DIRS"
    monkeypatch.delenv(key, raising=False)
    path = home / ".claude/settings.json"
    marker = path.with_name(".claude-skills-local-plugin")
    plugin = str(ROOT / "plugins/my-skills")
    assert m.main(["--apply"]) == 0
    assert not marker.exists() and key not in json.loads(path.read_text()).get("env", {})
    assert m.main(["--local-claude-plugin", "--apply"]) == 0
    assert marker.is_file()
    data = json.loads(path.read_text())
    data["env"] = {"KEEP": "one"}
    path.write_text(json.dumps(data))
    # A session can still export the missing entry from its pre-refresh settings.
    monkeypatch.setenv(key, "/other" + os.pathsep + plugin)
    assert m.main(["--apply"]) == 0
    data = json.loads(path.read_text())
    assert data["env"] == {"KEEP": "one", key: "/other" + os.pathsep + plugin}
    data["env"][key] = os.pathsep.join(["/keep-1", plugin, "/keep-2"])
    path.write_text(json.dumps(data))
    assert m.main(["--account-claude-plugin", "--apply"]) == 0
    assert not marker.exists()
    assert json.loads(path.read_text())["env"] == {"KEEP": "one", key: os.pathsep.join(["/keep-1", "/keep-2"])}
    before = path.read_bytes()
    assert m.main(["--apply"]) == 0
    assert m.main(["--account-claude-plugin", "--apply"]) == 0
    assert path.read_bytes() == before


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_local_claude_plugin_marker_stays_in_profile_with_linked_settings(inst, monkeypatch):
    m, home = inst
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_PLUGIN_DIRS", raising=False)
    profile = home / ".claude"
    profile.mkdir()
    settings = home / "dotfiles/settings.json"
    settings.parent.mkdir()
    settings.write_text("{}")
    (profile / "settings.json").symlink_to(settings)
    assert m.main(["--apply", "--local-claude-plugin"]) == 0
    assert (profile / ".claude-skills-local-plugin").is_file()
    assert not settings.with_name(".claude-skills-local-plugin").exists()
    assert json.loads(settings.read_text())["env"]["CLAUDE_CODE_PLUGIN_DIRS"] == str(ROOT / "plugins/my-skills")


def test_claude_source_change_refuses_unowned_marker(inst, monkeypatch):
    m, home = inst
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    marker = home / ".claude/.claude-skills-local-plugin"
    marker.parent.mkdir()
    marker.write_text("user data")
    assert m.main(["--account-claude-plugin", "--apply"]) == 3
    assert marker.read_text() == "user data"
    assert json.loads(marker.with_name("settings.json").read_text())["hooks"]["SessionStart"]
    assert m.main(["--apply"]) == 0


@pytest.mark.parametrize("env,exported", [
    ([], ""), ({"CLAUDE_CODE_PLUGIN_DIRS": []}, ""), ({}, "/shell-plugin"),
])
def test_local_plugin_refusal_still_installs_refresh_hook(inst, monkeypatch, env, exported):
    m, home = inst
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setenv("CLAUDE_CODE_PLUGIN_DIRS", exported)
    settings = home / ".claude/settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"env": env}))
    changes, refused = m.plan_claude_hook(home, local_plugin=True)
    assert len(changes) == len(refused) == 1
    changes[0][1]()
    data = json.loads(settings.read_text())
    assert data["env"] == env
    assert data["hooks"]["SessionStart"][0]["hooks"][0]["command"] == m.refresh_command()


def test_settings_export_from_active_profile_does_not_block_default_profile(inst, monkeypatch):
    m, home = inst
    active = home / "profile"
    active.mkdir()
    key = "CLAUDE_CODE_PLUGIN_DIRS"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(active))
    monkeypatch.setenv(key, "/only-in-active")
    (active / "settings.json").write_text(json.dumps({"env": {key: "/only-in-active"}}))
    assert m.main(["--local-claude-plugin"]) == 0
    settings = home / ".claude/settings.json"
    assert not settings.exists()
    assert m.main(["--local-claude-plugin", "--apply"]) == 0
    assert json.loads(settings.read_text())["env"][key] == str(ROOT / "plugins/my-skills")


def test_local_plugin_cannot_be_enabled_while_uninstalling(inst):
    m, home = inst
    assert m.main(["--apply", "--uninstall-optional", "--local-claude-plugin"]) == 1
    assert not (home / ".claude/settings.json").exists()


def test_claude_settings_that_are_not_json_are_left_alone(inst, capsys):
    m, home = inst
    settings = home / ".claude/settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text("{not json")
    assert m.main(["--apply"]) == 3
    assert settings.read_text() == "{not json" and "isn't valid JSON" in capsys.readouterr().out


def test_claude_plan_review_hook_runs_on_exit_plan_mode_and_keeps_user_hooks(inst):
    m, home = inst
    settings = home / ".claude/settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    mine = {"matcher": "Bash", "hooks": [{"type": "command", "command": "my-guard"}]}
    settings.write_text(json.dumps({"hooks": {"PreToolUse": [mine]}}))
    m.main(["--apply"])
    once = settings.read_text()
    pre = json.loads(once)["hooks"]["PreToolUse"]
    assert pre[0] == mine
    assert pre[1] == {"matcher": "ExitPlanMode", "hooks": [
        {"type": "command", "command": m.plan_review_command(), "timeout": 1800}]}
    assert os.access(ROOT / "bin/plan-review-hook", os.X_OK)
    m.main(["--apply"])
    assert settings.read_text() == once
    # An odd PreToolUse layout skips only the plan review hook; the refresh hook still installs.
    settings.write_text(json.dumps({"hooks": {"PreToolUse": {"odd": True}}}))
    m.main(["--apply"])
    data = json.loads(settings.read_text())
    assert data["hooks"]["PreToolUse"] == {"odd": True} and data["hooks"]["SessionStart"]


def test_codex_hook_block_is_valid_toml_and_keeps_existing_config(inst):
    tomllib = pytest.importorskip("tomllib")
    m, home = inst
    cfg = home / ".codex/config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text('model = "x"\n\n[[hooks.SessionStart]]\nmatcher = ""\n[[hooks.SessionStart.hooks]]\ntype = "command"\ncommand = "mine"\n')
    m.main(["--apply"])
    once = cfg.read_text()
    data = tomllib.loads(once)
    cmds = [h["command"] for g in data["hooks"]["SessionStart"] for h in g["hooks"]]
    assert data["model"] == "x" and cmds == ["mine", m.refresh_command()]
    m.main(["--apply"])
    assert cfg.read_text() == once


def test_install_refuses_anything_but_a_clean_install_clone(tmp_path, monkeypatch, capsys):
    m = load("inst_strict", ROOT / "bin/install")
    monkeypatch.setattr(m, "HOME", tmp_path)
    assert m.main(["--apply"]) == 1
    assert "not the install clone ~/.claude-skills" in capsys.readouterr().out


def test_clone_checks_fail_closed(tmp_path, monkeypatch):
    m = load("inst_closed", ROOT / "bin/install")
    monkeypatch.setattr(m, "HOME", tmp_path)
    monkeypatch.setattr(m, "ROOT", tmp_path / ".claude-skills")
    (tmp_path / ".claude-skills").mkdir()
    replies = {("branch", "--show-current"): "main", ("status", "--porcelain"): None,
               ("rev-parse", "--verify", "-q", "origin/main"): None}
    monkeypatch.setattr(m, "git", lambda *a: replies.get(a))
    problems = " | ".join(m.clone_problems())
    assert "couldn't read the clone's git status" in problems and "no origin/main" in problems


def test_codex_hook_is_refused_when_toml_cannot_be_checked(inst, monkeypatch):
    m, home = inst
    import builtins
    real = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", lambda n, *a, **k: (_ for _ in ()).throw(ModuleNotFoundError(n)) if n == "tomllib" else real(n, *a, **k))
    monkeypatch.setattr(m.shutil, "which", lambda exe: None)
    changes, refused = m.plan_codex_hook(home)  # plain config: the stricter structural check allows it
    assert len(changes) == 1 and refused == []
    cfg = home / ".codex/config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("hooks = {}\n")
    changes, refused = m.plan_codex_hook(home)
    assert changes == [] and "can't safely add the hook without Python 3.11+" in refused[0]


def test_codex_hook_refuses_config_it_would_break(inst):
    m, home = inst
    cfg = home / ".codex/config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("hooks = {}\n")
    changes, refused = m.plan_codex_hook(home)  # refused by tomllib (3.11+) or the stricter check (3.9)
    assert changes == [] and ("not be valid TOML" in refused[0] or "can't safely add the hook" in refused[0])


def test_config_changed_during_install_is_not_overwritten(inst, capsys):
    m, home = inst
    t = home / ".claude/CLAUDE.md"
    t.parent.mkdir(parents=True)
    t.write_text("mine\n")
    real = m.atomic_write
    def racing(path, old, new):
        if path == t:
            t.write_text("edited meanwhile\n")
        return real(path, old, new)
    m.atomic_write = racing
    m.main(["--apply"])
    assert t.read_text() == "edited meanwhile\n" and "changed while installing" in capsys.readouterr().out


# ---- bin/refresh ---------------------------------------------------------------

def git(cwd, *a):
    return subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def clone(tmp_path, monkeypatch):
    """An install clone of a copy of this repo, with a local bare repo as origin."""
    src = tmp_path / "src"
    shutil.copytree(ROOT, src, ignore=shutil.ignore_patterns(".git", ".xreview-logs", "dist", "__pycache__", ".pytest_cache"))
    git(src, "init", "-q", "-b", "main"); git(src, "config", "user.email", "t@t"); git(src, "config", "user.name", "t")
    git(src, "add", "."); git(src, "commit", "-qm", "base")
    bare = tmp_path / "origin.git"
    git(tmp_path, "clone", "-q", "--bare", str(src), str(bare))
    home = tmp_path / "home"
    home.mkdir()
    dest = home / ".claude-skills"
    git(tmp_path, "clone", "-q", str(bare), str(dest))
    set_profile(monkeypatch, home)
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.delenv("OPENCODE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    tools = os.environ["PATH"] if sys.platform == "win32" else "/usr/bin:/bin"
    monkeypatch.setenv("PATH", os.pathsep.join((str(home / ".local/bin"), tools)))
    for name in ("CLAUDE_PROJECT_DIR", "CLAUDE_SKILLS_REFRESH_TRIGGER"):
        monkeypatch.delenv(name, raising=False)
    return src, bare, dest, home


def refresh(dest, **env):
    return subprocess.run([sys.executable, str(dest / "bin/refresh")], capture_output=True, text=True,
                          env={**os.environ, **env}, timeout=60)


def push_change(src, bare, text):
    (src / "plugins/my-skills/skills/cross-review/EXTRA.md").write_text(text)
    git(src, "add", "."); git(src, "commit", "-qm", "change"); git(src, "push", "-q", str(bare), "main")


def test_refresh_fast_forwards_main_and_installs(clone):
    src, bare, dest, home = clone
    push_change(src, bare, "new\n")
    r = refresh(dest)
    assert r.returncode == 0 and "updated to" in r.stdout
    assert (dest / "plugins/my-skills/skills/cross-review/EXTRA.md").read_text() == "new\n"
    assert is_skill_link(home / ".agents/skills/cross-review")
    assert ("bin/refresh" in (home / ".claude/settings.json").read_text(encoding="utf-8") or "powershell.exe -NoProfile -EncodedCommand" in (home / ".claude/settings.json").read_text(encoding="utf-8"))
    r = refresh(dest)
    assert r.returncode == 0 and r.stdout == ""  # nothing to say the second time


def test_refresh_reports_installer_crash_on_new_and_unchanged_heads(clone):
    src, bare, dest, home = clone
    push_change(src, bare, "new\n")
    (home / ".claude/settings.json").mkdir(parents=True)
    error_name = "PermissionError" if sys.platform == "win32" else "IsADirectoryError"
    for attempt in range(2):
        result = refresh(dest)
        assert result.returncode == 0
        assert "install incomplete" in result.stdout and error_name in result.stdout
        assert ("updated to" in result.stdout) == (attempt == 0)
    assert not (home / ".local/bin/xreview").exists()


def test_refresh_reports_installer_timeout_after_fast_forward(clone):
    src, bare, dest, _ = clone
    (src / "bin/install").write_text("import time; time.sleep(30)\n")
    push_change(src, bare, "new\n")
    result = refresh(dest, CLAUDE_SKILLS_REFRESH_SECONDS="2")
    assert result.returncode == 0
    assert "installer ran out" in result.stdout and "updated to" in result.stdout


def test_refresh_leaves_local_changes_alone(clone):
    src, bare, dest, home = clone
    push_change(src, bare, "new\n")
    (dest / "README.md").write_text("edited\n")
    r = refresh(dest)
    assert r.returncode == 0 and "local changes" in r.stdout
    assert not (dest / "plugins/my-skills/skills/cross-review/EXTRA.md").exists()


def test_refresh_never_fails_when_offline(clone):
    src, bare, dest, home = clone
    git(dest, "remote", "set-url", "origin", "https://github.invalid/x/y.git")
    r = refresh(dest)
    assert r.returncode == 0 and "skipped the update" in r.stdout
    assert is_skill_link(home / ".agents/skills/cross-review")  # still (re)installs what it has


@pytest.mark.skipif(sys.platform == "win32", reason="exercises direct POSIX flock interoperability")
def test_refresh_does_not_race_another_refresh(clone):
    import fcntl
    src, bare, dest, home = clone
    push_change(src, bare, "new\n")
    with open(dest / ".git/claude-skills-refresh.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        r = refresh(dest)
    assert r.returncode == 0 and r.stdout == ""
    assert not (dest / "plugins/my-skills/skills/cross-review/EXTRA.md").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="exercises POSIX signals or process groups")
def test_refresh_stays_within_budget_and_kills_what_it_started(clone):
    src, bare, dest, home = clone
    git(dest, "config", "protocol.ext.allow", "always")
    marker = "xrefresh-hang-marker"
    hang = dest.parent / f"{marker}.sh"  # a "server" that never answers, and starts a child of its own
    pidfile = dest.parent / "child.pid"
    hang.write_text(f"#!/bin/sh\nsleep 30 &\necho $! > {pidfile}\nwait\n")
    hang.chmod(0o755)
    git(dest, "remote", "set-url", "origin", f"ext::{hang}")
    import time
    t = time.monotonic()
    r = refresh(dest, CLAUDE_SKILLS_REFRESH_SECONDS="3")
    took = time.monotonic() - t
    assert r.returncode == 0 and 2.5 < took < 6, (took, r.stdout)  # it really hung, and the budget held
    assert "budget" in r.stdout
    time.sleep(0.3)
    left = subprocess.run(["pgrep", "-af", marker], capture_output=True, text=True).stdout
    assert left == "", left  # the "server" is gone
    child = int(pidfile.read_text())
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(child)], capture_output=True, text=True).stdout.strip()
    assert state in ("", "Z") or state.startswith("Z"), f"its sleep child survived ({state})"  # works on Linux and macOS


def test_refresh_only_touches_the_install_clone(clone, tmp_path):
    src, bare, dest, home = clone
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(bare), str(other))
    push_change(src, bare, "new\n")
    r = refresh(other)
    assert "isn't the install clone" in r.stdout
    assert not (other / "plugins/my-skills/skills/cross-review/EXTRA.md").exists()


def refresh_log(home):
    return (home / ".local/state/claude-skills/refresh.log").read_text().splitlines()


@pytest.mark.skipif(sys.platform == "win32", reason="exercises direct POSIX flock interoperability")
def test_refresh_logs_each_outcome(clone):
    import fcntl
    src, bare, dest, home = clone
    push_change(src, bare, "new\n")
    refresh(dest, CLAUDE_SKILLS_REFRESH_TRIGGER="timer")
    refresh(dest, CLAUDE_PROJECT_DIR="/somewhere")
    with open(dest / ".git/claude-skills-refresh.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        refresh(dest)
    (dest / "README.md").write_text("edited\n")
    refresh(dest)
    lines = refresh_log(home)
    assert [result(l) for l in lines] == ["updated", "unchanged", "busy", "skipped"]
    assert "trigger=timer" in lines[0] and "updated to" in lines[0] and "->" in lines[0] and "installed=" in lines[0]
    assert "trigger=claude-hook" in lines[1] and "trigger=other" in lines[2] and "local changes" in lines[3]


def result(line):
    return line.split("result=")[1].split()[0]


def test_refresh_logs_fetch_failure_timeout_and_interrupted_update(clone):
    src, bare, dest, home = clone
    git(dest, "remote", "set-url", "origin", "https://github.invalid/x/y.git")
    refresh(dest)
    git(dest, "remote", "set-url", "origin", str(bare))
    (src / "bin/install").write_text("import time; time.sleep(30)\n")
    push_change(src, bare, "new\n")
    refresh(dest, CLAUDE_SKILLS_REFRESH_SECONDS="2")
    lines = refresh_log(home)
    assert [result(l) for l in lines] == ["fetch-failed", "install-incomplete"]
    assert lines[1].split("clone=")[1].split()[0].split("->")[0] != lines[1].split("->")[1].split()[0]  # the move is logged


@pytest.mark.skipif(sys.platform == "win32", reason="exercises a POSIX shell script")
def test_refresh_logs_a_timeout_before_the_update(clone):
    src, bare, dest, home = clone
    git(dest, "config", "protocol.ext.allow", "always")
    hang = dest.parent / "hang.sh"
    hang.write_text("#!/bin/sh\nsleep 30\n")
    hang.chmod(0o755)
    git(dest, "remote", "set-url", "origin", f"ext::{hang}")
    refresh(dest, CLAUDE_SKILLS_REFRESH_SECONDS="2")
    assert result(refresh_log(home)[-1]) == "timeout"


@pytest.mark.skipif(sys.platform == "win32", reason="exercises POSIX signals or process groups")
def test_refresh_stops_its_children_when_terminated(clone):
    import signal, time
    src, bare, dest, home = clone
    pidfile = dest.parent / "child.pid"
    hang = dest.parent / "hang.sh"
    hang.write_text(f"#!/bin/sh\nsleep 30 &\necho $! > {pidfile}\nwait\n")
    hang.chmod(0o755)
    git(dest, "config", "protocol.ext.allow", "always")
    git(dest, "remote", "set-url", "origin", f"ext::{hang}")
    p = subprocess.Popen([sys.executable, str(dest / "bin/refresh")], stdout=subprocess.PIPE, text=True,
                         env={**os.environ, "CLAUDE_SKILLS_REFRESH_SECONDS": "12"})
    deadline = time.monotonic() + 8
    while not pidfile.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.2)
    p.send_signal(signal.SIGTERM)
    p.communicate(timeout=10)
    assert result(refresh_log(home)[-1]) == "terminated"
    state = subprocess.run(["ps", "-o", "stat=", "-p", pidfile.read_text().strip()], capture_output=True, text=True).stdout.strip()
    assert state in ("", "Z") or state.startswith("Z")


@pytest.fixture
def sigterm(monkeypatch):
    """A loaded bin/refresh with its SIGTERM handler installed, and a way to send a real signal to this process."""
    import signal
    m = load("refresh_signal", ROOT / "bin/refresh")
    m.set_budget()
    old = signal.signal(signal.SIGTERM, m.on_sigterm)
    yield m, lambda: os.kill(os.getpid(), signal.SIGTERM)
    signal.signal(signal.SIGTERM, old)


@pytest.mark.skipif(sys.platform == "win32", reason="exercises POSIX SIGTERM while spawning")
def test_sigterm_while_a_command_starts_does_not_lose_the_child(sigterm, monkeypatch):
    import time
    m, send = sigterm
    real, started = m.subprocess.Popen, []

    def popen(*args, **kw):
        p = real(*args, **kw)
        started.append(p)
        send()  # the child exists, and run() doesn't hold it yet
        return p
    monkeypatch.setattr(m.subprocess, "Popen", popen)
    t = time.monotonic()
    with pytest.raises(m.Terminated):
        m.run(["sleep", "30"])
    assert time.monotonic() - t < 5 and started[0].wait(timeout=5) != 0


@pytest.mark.skipif(sys.platform == "win32", reason="exercises POSIX SIGTERM while spawning")
def test_sigterm_while_a_command_fails_to_start(sigterm, monkeypatch):
    m, send = sigterm

    def popen(*args, **kw):
        send()
        raise FileNotFoundError("no such program")
    monkeypatch.setattr(m.subprocess, "Popen", popen)
    with pytest.raises(m.Terminated):
        m.run(["nothing"])
    assert not m.STARTING["now"]


def test_status_dates_the_timers_errors_only_while_there_is_a_timer(clone):
    src, bare, dest, home = clone
    err = home / "Library/Logs/claude-skills-refresh-timer.err"
    err.parent.mkdir(parents=True)
    err.write_text("env: python3: No such file or directory\n")
    assert "timer errors" not in refresh_status(dest).stdout  # no timer is set up
    plist_path(home).parent.mkdir(parents=True)
    plist_path(home).write_text("x")
    out = refresh_status(dest).stdout
    assert "timer errors" in out and "last written 20" in out
    err.write_text("")
    assert "timer errors" not in refresh_status(dest).stdout


def installed_marker(home):
    return home / ".local/state/claude-skills/installed.json"


def test_install_records_the_commit_it_finished(clone):
    src, bare, dest, home = clone
    refresh(dest)
    first = json.loads(installed_marker(home).read_text())
    assert first["schemaVersion"] == 1 and first["commit"] == git(dest, "rev-parse", "HEAD") and len(first["commit"]) == 40
    assert first["installedAt"].endswith("Z")
    stat = installed_marker(home).stat()
    refresh(dest)
    assert installed_marker(home).stat().st_mtime_ns == stat.st_mtime_ns  # nothing changed, so not rewritten
    push_change(src, bare, "new\n")
    refresh(dest)
    second = json.loads(installed_marker(home).read_text())
    assert second["commit"] == git(dest, "rev-parse", "HEAD") != first["commit"]
    remove_skill_link(home / ".agents/skills/cross-review")
    before = installed_marker(home).stat().st_mtime_ns
    refresh(dest)
    assert installed_marker(home).stat().st_mtime_ns > before  # a repair is a change


def test_a_partial_install_keeps_the_last_verified_commit(clone):
    src, bare, dest, home = clone
    refresh(dest)
    before = installed_marker(home).read_text()
    remove_skill_link(home / ".agents/skills/cross-review")
    (home / ".agents/skills/cross-review").mkdir()  # the user's own folder: the installer skips the link
    push_change(src, bare, "new\n")
    assert "install incomplete" in refresh(dest).stdout
    assert git(dest, "rev-parse", "HEAD") not in before and installed_marker(home).read_text() == before
    (home / ".agents/skills/cross-review").rmdir()
    refresh(dest)
    assert json.loads(installed_marker(home).read_text())["commit"] == git(dest, "rev-parse", "HEAD")


def test_marker_is_not_written_when_the_clone_moved_during_the_install(inst, monkeypatch):
    m, home = inst
    heads = iter(["a" * 40, "b" * 40])
    real = m.git
    monkeypatch.setattr(m, "git", lambda *a: next(heads) if a == ("rev-parse", "HEAD") else real(*a))
    assert m.main(["--apply", "--quiet"]) == 0 and not installed_marker(home).exists()


@pytest.mark.parametrize("old", ["{not json", "[]", '{"schemaVersion": 2, "commit": "%s"}'])
def test_marker_replaces_one_it_does_not_understand(clone, old):
    src, bare, dest, home = clone
    refresh(dest)
    head = git(dest, "rev-parse", "HEAD")
    installed_marker(home).write_text(old.replace("%s", head))
    refresh(dest)
    assert json.loads(installed_marker(home).read_text())["schemaVersion"] == 1


def test_a_dry_run_and_an_unwritable_marker_change_nothing(clone):
    src, bare, dest, home = clone
    subprocess.run([sys.executable, str(dest / "bin/install")], capture_output=True, text=True, timeout=60)
    assert not installed_marker(home).exists()
    installed_marker(home).parent.parent.mkdir(parents=True)
    installed_marker(home).parent.write_text("a file where the folder should be")
    cmd = [sys.executable, str(dest / "bin/install"), "--apply"]
    quiet = subprocess.run([*cmd, "--quiet"], capture_output=True, text=True, timeout=60)
    assert quiet.returncode == 0 and is_skill_link(home / ".agents/skills/cross-review")
    assert quiet.stderr == ""
    normal = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert normal.returncode == 0 and "couldn't write" in normal.stderr


@pytest.mark.parametrize("key,value", [("remote.origin.promisor", "true"),
                                       ("remote.origin.partialclonefilter", "blob:none"),
                                       ("extensions.partialclone", "origin")])
def test_status_refuses_a_partial_clone(clone, key, value):
    src, bare, dest, home = clone
    refresh(dest)
    git(dest, "config", key, value)
    push_change(src, bare, "new\n")
    before = sorted(str(p) for p in (dest / ".git/objects").rglob("*"))
    r = refresh_status(dest)
    assert r.returncode == 1 and "partial clone" in r.stdout and "installed files" not in r.stdout
    assert sorted(str(p) for p in (dest / ".git/objects").rglob("*")) == before


def test_refresh_reruns_the_installer_when_the_clone_is_already_current(clone):
    src, bare, dest, home = clone
    refresh(dest)
    link = home / ".agents/skills/cross-review"
    remove_skill_link(link)
    r = refresh(dest)
    assert r.stdout == "" and is_skill_link(link)
    assert result(refresh_log(home)[-1]) == "repaired"


def test_unwritable_log_never_changes_the_outcome(clone):
    src, bare, dest, home = clone
    push_change(src, bare, "new\n")
    (home / ".local/state").mkdir(parents=True)
    (home / ".local/state/claude-skills").write_text("a file where the folder should be")
    r = refresh(dest)
    assert r.returncode == 0 and "updated to" in r.stdout and "log" not in r.stdout
    assert (dest / "plugins/my-skills/skills/cross-review/EXTRA.md").exists()


def test_log_is_trimmed(clone):
    src, bare, dest, home = clone
    log = home / ".local/state/claude-skills/refresh.log"
    log.parent.mkdir(parents=True)
    log.write_text("".join(f"old line {i} {'x' * 40}\n" for i in range(20000)))  # over 1 MB, under 500 KB for 5,000 lines
    refresh(dest)
    lines = refresh_log(home)
    assert len(lines) == 5000 and "result=" in lines[-1] and "old line 19999 " in lines[-2]
    assert log.stat().st_size < 600_000


def test_log_trim_keeps_long_lines_below_the_trigger():
    m = load("refresh_trim", ROOT / "bin/refresh")
    assert len(m.trim("y" * 400 + "\n" + ("z" * 999 + "\n") * 5000)) <= m.LOG_KEEP_BYTES
    assert len(m.trim("a\n" * 9000).splitlines()) == 5000


def test_refresh_rejects_unknown_arguments(clone):
    src, bare, dest, home = clone
    push_change(src, bare, "new\n")
    for args in (["--stats"], ["--status", "-v"], ["--help"]):
        r = subprocess.run([sys.executable, str(dest / "bin/refresh"), *args], capture_output=True, text=True, timeout=60)
        assert r.returncode == 2 and "usage" in r.stdout
    assert not (dest / "plugins/my-skills/skills/cross-review/EXTRA.md").exists() and not (home / ".local").exists()


def refresh_status(dest):
    return subprocess.run([sys.executable, str(dest / "bin/refresh"), "--status"], capture_output=True, text=True, timeout=60)


def test_status_reports_behind_and_installed_state_without_changing_anything(clone):
    src, bare, dest, home = clone
    refresh(dest)
    r = refresh_status(dest)
    assert r.returncode == 0, r.stdout
    assert "clone is current" in r.stdout and "installed files: match" in r.stdout and "result=" in r.stdout
    push_change(src, bare, "new\n")
    remove_skill_link(home / ".agents/skills/cross-review")
    snapshot = lambda: (git(dest, "rev-parse", "HEAD", "refs/remotes/origin/main"),
                        (dest / ".git/index").read_bytes(), (dest / ".git/index").stat().st_mtime_ns)
    (dest / "README.md").touch()  # makes plain `git status` rewrite the index
    before = snapshot()
    r = refresh_status(dest)
    assert r.returncode == 1
    assert "different from" in r.stdout and "installed files: differ" in r.stdout and "link Codex skill" in r.stdout
    assert snapshot() == before  # no fetch, no ref moved, no index rewritten
    assert not (home / ".agents/skills/cross-review").exists()  # the dry run changed nothing
    assert len(refresh_log(home)) == 1  # a status check isn't a run


def test_status_names_ahead_diverged_and_blocked_clones(clone):
    src, bare, dest, home = clone
    refresh(dest)
    ident = ["-c", "user.email=t@t", "-c", "user.name=t"]
    git(dest, *ident, "commit", "-q", "--allow-empty", "-m", "local")
    r = refresh_status(dest)
    assert "ahead of" in r.stdout and "can't be updated" in r.stdout and "behind" not in r.stdout and r.returncode == 1
    git(src, *ident, "commit", "-q", "--allow-empty", "-m", "remote")
    git(src, "push", "-q", str(bare), "main")
    r = refresh_status(dest)
    assert "different from" in r.stdout and r.returncode == 1  # not fetched yet, so ancestry is unknown
    git(dest, "fetch", "-q", "origin")
    assert "diverged from" in refresh_status(dest).stdout
    git(dest, "reset", "-q", "--hard", "HEAD~1")
    r = refresh_status(dest)
    assert "behind" in r.stdout and "current" not in r.stdout.split("GitHub main")[1] and r.returncode == 1


def test_status_counts_what_the_installer_skipped(clone):
    src, bare, dest, home = clone
    refresh(dest)
    link = home / ".agents/skills/cross-review"
    remove_skill_link(link)
    link.mkdir()  # the user's own folder where a skill link belongs: the installer leaves it alone
    r = refresh_status(dest)
    assert r.returncode == 1 and "except 1 item(s) the installer skipped" in r.stdout and "skipped:" in r.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="exercises a POSIX shell script")
def test_status_prints_local_facts_when_the_network_hangs(clone):
    src, bare, dest, home = clone
    refresh(dest)
    git(dest, "config", "protocol.ext.allow", "always")
    hang = dest.parent / "hang.sh"
    hang.write_text("#!/bin/sh\nsleep 30\n")
    hang.chmod(0o755)
    git(dest, "remote", "set-url", "origin", f"ext::{hang}")
    r = subprocess.run([sys.executable, str(dest / "bin/refresh"), "--status"], capture_output=True, text=True,
                       env={**os.environ, "CLAUDE_SKILLS_REFRESH_SECONDS": "3"}, timeout=60)
    assert r.returncode == 1 and "installed files: match" in r.stdout and "last refresh:" in r.stdout and "unknown" in r.stdout


def test_https_url_conversion():
    m = load("refresh_mod", ROOT / "bin/refresh")
    assert m.https_url("git@github.com:sn8kesec/agentic-workflow.git") == "https://github.com/sn8kesec/agentic-workflow.git"
    assert m.https_url("ssh://git@github.com/a/b.git") == "https://github.com/a/b.git"


@pytest.fixture
def timer(inst, monkeypatch, tmp_path):
    if sys.platform == "win32":
        pytest.skip("launchd timer fixture requires POSIX")
    """bin/install with a fake launchctl that tracks whether the job is loaded."""
    m, home = inst
    calls, state = [], {"loaded": False, "bootstraps_to_fail": 0, "bootout_fails": False}
    bin_dir = tmp_path / "ghbin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text("#!/bin/sh\n")
    (bin_dir / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{home / '.local/bin'}:{bin_dir}:/usr/bin:/bin")
    monkeypatch.setattr(m.sys, "platform", "darwin")
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    for name in ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_PLUGIN_DIRS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(m.time, "sleep", lambda s: None)

    def fake(*args):
        calls.append(args)
        ok = True
        if args[0] == "print":
            ok = state["loaded"]
        elif args[0] == "bootout":
            if state["bootout_fails"]:
                ok = False
            else:
                state["loaded"] = False
        elif args[0] == "bootstrap":
            assert (home / "Library/Logs").is_dir()
            if state["bootstraps_to_fail"] > 0:
                state["bootstraps_to_fail"] -= 1
                ok = False
            else:
                state["loaded"] = True
        return subprocess.CompletedProcess(args, 0 if ok else 5, "", "" if ok else "Bootstrap failed: 5")
    monkeypatch.setattr(m, "launchctl", fake)
    (home / ".local/bin").mkdir(parents=True)
    (home / ".local/bin/xreview").symlink_to(ROOT / "bin/xreview")
    return m, home, calls, state, bin_dir


def plist_path(home):
    return home / "Library/LaunchAgents/com.sn8kesec.claude-skills-refresh.plist"


def test_a_plain_install_never_sets_up_the_timer(timer):
    m, home, calls, state, _ = timer
    assert m.main(["--apply", "--quiet"]) == 0
    assert not plist_path(home).exists() and calls == []


def test_timer_dry_run_changes_nothing(timer, capsys):
    m, home, calls, state, _ = timer
    m.main(["--timer"])
    assert "run bin/refresh every 120s" in capsys.readouterr().out
    assert not plist_path(home).exists() and not state["loaded"]


def test_timer_plist_is_loaded_reloaded_and_removed(timer):
    import plistlib
    m, home, calls, state, bin_dir = timer
    assert m.main(["--timer", "--apply", "--quiet"]) == 0
    data = plistlib.loads(plist_path(home).read_bytes())
    assert data["Label"] == "com.sn8kesec.claude-skills-refresh" and data["StartInterval"] == 120 and data["RunAtLoad"]
    assert data["ProgramArguments"] == [str(ROOT / "bin/refresh")]
    path = data["EnvironmentVariables"]["PATH"].split(":")
    assert path[0] == str(home / ".local/bin") and str(bin_dir) in path and "/opt/homebrew/bin" in path and "/usr/bin" in path
    assert data["EnvironmentVariables"]["CLAUDE_SKILLS_REFRESH_TRIGGER"] == "timer"
    assert data["EnvironmentVariables"]["CLAUDE_SKILLS_REFRESH_SECONDS"] == "12"
    assert data["StandardErrorPath"] == str(home / "Library/Logs/claude-skills-refresh-timer.err")
    assert state["loaded"]
    calls.clear()
    assert m.main(["--timer", "--apply", "--quiet"]) == 0
    assert not [c for c in calls if c[0] in ("bootout", "bootstrap")]  # already as wanted: nothing restarted
    plist_path(home).write_bytes(plist_path(home).read_bytes().replace(b"<integer>120</integer>", b"<integer>60</integer>"))
    assert m.main(["--timer", "--apply", "--quiet"]) == 0  # a changed plist is rewritten and the running job replaced
    assert plistlib.loads(plist_path(home).read_bytes())["StartInterval"] == 120
    assert [c[0] for c in calls if c[0] in ("bootout", "bootstrap")] == ["bootout", "bootstrap"]
    assert m.main(["--no-timer", "--apply", "--quiet"]) == 0
    assert not plist_path(home).exists() and not state["loaded"]
    assert m.main(["--no-timer", "--apply", "--quiet"]) == 0  # nothing left to do


def test_timer_retries_bootstrap_while_the_old_job_is_still_exiting(timer):
    m, home, calls, state, _ = timer
    state["bootstraps_to_fail"] = 3
    assert m.main(["--timer", "--apply", "--quiet"]) == 0 and state["loaded"]


def test_timer_that_cannot_load_leaves_no_plist_for_the_next_login(timer, capsys):
    m, home, calls, state, _ = timer
    state["bootstraps_to_fail"] = 99
    assert m.main(["--timer", "--apply", "--quiet"]) == 3
    assert "launchctl bootstrap failed: Bootstrap failed: 5" in capsys.readouterr().out
    assert not plist_path(home).exists()


def test_failed_timer_change_restores_the_previous_plist(timer, capsys):
    m, home, calls, state, _ = timer
    assert m.main(["--timer", "--apply", "--quiet"]) == 0
    old = plist_path(home).read_bytes()
    plist_path(home).write_bytes(old.replace(b"<integer>120</integer>", b"<integer>60</integer>"))
    changed = plist_path(home).read_bytes()
    state["bootstraps_to_fail"] = 10
    assert m.main(["--timer", "--apply", "--quiet"]) == 3
    assert plist_path(home).read_bytes() == changed and state["loaded"]  # the old job is back too
    state["bootout_fails"] = True
    assert m.main(["--timer", "--apply", "--quiet"]) == 3
    assert "launchctl bootout failed" in capsys.readouterr().out
    assert plist_path(home).read_bytes() == changed and state["loaded"]
    assert m.main(["--no-timer", "--apply", "--quiet"]) == 3 and plist_path(home).exists()


def test_no_timer_works_from_a_broken_clone_and_changes_nothing_else(timer, monkeypatch):
    m, home, calls, state, _ = timer
    assert m.main(["--timer", "--apply", "--quiet"]) == 0
    monkeypatch.setattr(m, "clone_problems", lambda: ["the clone has local changes"])
    (home / ".local/bin/xreview").unlink()  # unlink first: writing through the link would edit the repo
    (home / ".local/bin/xreview").write_text("not ours")
    before = {str(p) for p in home.rglob("*")}
    assert m.main(["--no-timer", "--apply", "--quiet"]) == 0
    assert not plist_path(home).exists() and not state["loaded"]
    assert m.main(["--timer", "--apply", "--quiet"]) == 1  # turning it on still needs a healthy clone
    assert {str(p) for p in home.rglob("*")} - before == set()
    assert (home / ".local/bin/xreview").read_text() == "not ours"


def test_timer_refuses_environments_it_would_not_see(timer, monkeypatch, capsys):
    m, home, calls, state, _ = timer
    for var in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME", "OPENCODE_CONFIG_DIR", "GROK_HOME"):
        monkeypatch.setenv(var, str(home / "elsewhere"))
        assert m.main(["--timer", "--apply", "--quiet"]) == 3 and var in capsys.readouterr().out
        monkeypatch.delenv(var)
    monkeypatch.setenv("CLAUDE_CODE_PLUGIN_DIRS", "/x")
    assert m.main(["--timer", "--apply", "--quiet"]) == 3 and "CLAUDE_CODE_PLUGIN_DIRS" in capsys.readouterr().out
    (home / ".claude").mkdir(exist_ok=True)
    (home / ".claude/settings.json").write_text(json.dumps({"env": {"CLAUDE_CODE_PLUGIN_DIRS": "/x"}}))
    assert m.main(["--timer", "--apply", "--quiet"]) == 0  # a session exports what its settings hold


def test_timer_needs_the_base_install(timer, capsys):
    m, home, calls, state, _ = timer
    (home / ".local/bin/xreview").unlink()
    assert m.main(["--timer", "--apply", "--quiet"]) == 3
    assert "run bin/install --apply first" in capsys.readouterr().out and not plist_path(home).exists()


def test_timer_refusal_says_when_a_timer_is_already_on(timer, monkeypatch, capsys):
    m, home, calls, state, _ = timer
    assert m.main(["--timer", "--apply", "--quiet"]) == 0
    capsys.readouterr()
    monkeypatch.setenv("CODEX_HOME", str(home / "elsewhere"))
    assert m.main(["--timer", "--apply", "--quiet"]) == 3
    assert "keeps running as it was" in capsys.readouterr().out and state["loaded"]


def test_timer_messages_fit(timer, capsys):
    m, home, calls, state, _ = timer
    m.main(["--no-timer"])
    assert "timer is already off" in capsys.readouterr().out
    m.main(["--timer", "--apply"])
    out = capsys.readouterr().out
    assert "start a new session" not in out and "applied: run bin/refresh every 120s" in out


def test_timer_needs_gh_and_leaves_other_plists_alone(timer, capsys, monkeypatch):
    m, home, calls, state, _ = timer
    monkeypatch.setenv("PATH", "/nonexistent")
    monkeypatch.setattr(m, "TIMER_DIRS", ())
    assert m.main(["--timer", "--apply", "--quiet"]) == 3 and "gh not found" in capsys.readouterr().out
    plist_path(home).parent.mkdir(parents=True)
    plist_path(home).write_text("someone else's file")
    for flag in ("--timer", "--no-timer"):
        assert m.main([flag, "--apply", "--quiet"]) == 3
        assert "isn't ours" in capsys.readouterr().out
    assert plist_path(home).read_text() == "someone else's file" and not state["loaded"]
    import plistlib
    plist_path(home).write_bytes(plistlib.dumps(["an array"]))
    assert m.main(["--timer", "--apply", "--quiet"]) == 3 and "isn't ours" in capsys.readouterr().out


def test_timer_is_macos_only_and_flags_cannot_be_combined(inst, monkeypatch, capsys):
    if sys.platform == "win32":
        m, _ = inst
        assert m.main(["--timer"]) != 0
        assert "not supported on Windows" in capsys.readouterr().out
        return
    m, home = inst
    monkeypatch.setattr(m.sys, "platform", "linux")
    assert m.main(["--timer", "--apply", "--quiet"]) == 3 and "macOS only" in capsys.readouterr().out
    assert m.main(["--timer", "--no-timer"]) == 1
    for flag in ("--uninstall-optional", "--enable-optional", "--local-claude-plugin", "--account-claude-plugin"):
        assert m.main(["--no-timer", flag]) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_symlinked_dotfile_keeps_its_link(inst):
    m, home = inst
    real = home / "dotfiles/CLAUDE.md"
    real.parent.mkdir(parents=True)
    real.write_text("mine\n")
    (home / ".claude").mkdir()
    (home / ".claude/CLAUDE.md").symlink_to(real)
    m.main(["--apply"])
    assert (home / ".claude/CLAUDE.md").is_symlink() and "## Cross-review" in real.read_text()


def test_settings_edit_between_reads_is_not_lost(inst, monkeypatch):
    m, home = inst
    settings = home / ".claude/settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"a": 1}')
    changes, _ = m.plan_claude_hook(home)
    settings.write_text('{"a": 2}')  # edited after install read it
    with pytest.raises(RuntimeError):
        changes[0][1]()
    assert json.loads(settings.read_text()) == {"a": 2}


def test_tools_are_executable_in_git():
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-s", "bin"], capture_output=True, text=True).stdout
    modes = {line.split()[-1]: line.split()[0] for line in out.splitlines()}
    assert all(modes.get(f"bin/{t}") == "100755" for t in ("install", "refresh", "xreview")), modes


@pytest.mark.parametrize("cfg,ok", [
    ('model = "x"\n', True),
    ('[[hooks.SessionStart]]\nmatcher = ""\n', False),
    ("hooks.SessionStart = []\n", False),
    ('"hooks" = {}\n', False),
    ('[hooks.state]\n\n[hooks.state."/x:session_start:0:0"]\ntrusted_hash = "sha256:t"\nenabled = true\n', True),
    ('[hooks.state."/x:session_start:0:0"]\nenabled = true\n\n[[hooks.SessionStart]]\nmatcher = ""\n', False),
    ('model = "x"  # hooks only in a comment\n', True),
    ("hooks = {}\n", False),
    ("[hooks.SessionStart]\nx = 1\n", False),
    ("[hooks]\nSessionStart = []\n", False),
])
def test_structural_toml_check_without_tomllib(inst, cfg, ok):
    m, home = inst
    assert (m.structural_toml_problem(cfg) is None) == ok


def test_install_exits_3_when_something_was_skipped(inst):
    m, home = inst
    settings = home / ".claude/settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text("{bad")
    assert m.main(["--apply"]) == 3


def test_replaced_text_is_backed_up_with_its_permissions(inst):
    m, home = inst
    t = home / ".claude/CLAUDE.md"
    t.parent.mkdir(parents=True)
    t.write_text("mine\n")
    t.chmod(0o600)
    original_mode = t.stat().st_mode & 0o777
    m.main(["--apply"])
    backup = home / ".claude/CLAUDE.md.claude-skills-backup"
    assert backup.read_text(encoding="utf-8") == "mine\n" and backup.stat().st_mode & 0o777 == original_mode
    assert not [p for p in t.parent.iterdir() if ".backup-" in p.name or p.name.endswith(".tmp")]


@pytest.mark.parametrize("value", ["8s", "-1", "99", "inf", "nan"])
def test_bad_refresh_budget_falls_back_safely(clone, value):
    src, bare, dest, home = clone
    r = refresh(dest, CLAUDE_SKILLS_REFRESH_SECONDS=value)
    assert r.returncode == 0 and "Traceback" not in r.stdout + r.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_unknown_xreview_link_is_not_replaced(inst, capsys):
    m, home = inst
    link = home / ".local/bin/xreview"
    link.parent.mkdir(parents=True)
    link.symlink_to("/opt/some-claude-skills-fork/bin/xreview")
    assert m.main(["--apply"]) == 1
    assert os.readlink(link) == "/opt/some-claude-skills-fork/bin/xreview"


# ---- repo-hygiene inventory ----------------------------------------------------

def load_inventory():
    return load("inventory_mod", ROOT / "plugins/my-skills/skills/repo-hygiene/scripts/inventory.py")


def test_inventory_reports_unreadable_local_state_as_unknown(tmp_path, monkeypatch):
    inv = load_inventory()
    def fake_run(*cmd, cwd=None):
        if "rev-parse" in cmd:
            return str(tmp_path)
        if "status" in cmd or "stash" in cmd:
            return None
        return ""
    monkeypatch.setattr(inv, "run", fake_run)
    out = inv.local(str(tmp_path), "main")
    assert out["dirty_files"] is None and out["stashes"] is None
    assert "couldn't read git status" in out["errors"] and "couldn't read stashes" in out["errors"]


def test_inventory_distinguishes_omitted_missing_and_wrong_clone(tmp_path):
    inv = load_inventory()
    assert inv.local(None, "main", "owner/repo") is None
    assert inv.local(str(tmp_path / "missing"), "main", "owner/repo")["errors"]
    git(tmp_path, "init", "-b", "main")
    git(tmp_path, "remote", "add", "origin", "https://github.com/owner/other.git")
    assert inv.local(str(tmp_path), "main", "owner/repo")["errors"]
    git(tmp_path, "remote", "set-url", "origin", "ssh://git@github.com/Owner/Repo.git")
    (tmp_path / "nested").mkdir()
    (tmp_path / "CLAUDE.local.md").touch()
    result = inv.local(str(tmp_path / "nested"), "main", "owner/repo")
    assert result["untracked_local_instruction_files"] == ["CLAUDE.local.md"]


def test_inventory_paginates_branches_and_prs_independently(monkeypatch):
    inv = load_inventory()
    def page(refs, refs_next, prs, prs_next):
        return json.dumps({"data": {"repository": {
            "defaultBranchRef": {"name": "main"},
            "refs": {"pageInfo": {"hasNextPage": refs_next, "endCursor": "r2"}, "nodes": refs},
            "pullRequests": {"pageInfo": {"hasNextPage": prs_next, "endCursor": "p2"}, "nodes": prs}}}})
    ref = lambda n: {"name": n, "target": {"oid": "a" * 40, "committedDate": None}, "compare": {},
                     "associatedPullRequests": {"nodes": []}}
    pr = lambda n: {"number": n, "title": "t", "isDraft": False, "headRefName": "h", "headRefOid": "b" * 40,
                    "updatedAt": None, "createdAt": None, "mergeable": "MERGEABLE", "author": None,
                    "commits": {"nodes": []}}
    pages = iter([page([ref("x")], False, [pr(1)], True), page([ref("x")], False, [pr(2)], False)])
    def fake_run(*cmd, cwd=None):
        return "main" if cmd[:3] == ("gh", "repo", "view") else next(pages)
    monkeypatch.setattr(inv, "run", fake_run)
    out = inv.remote("o", "r")
    assert [b["name"] for b in out["branches"]] == ["x"]  # refs finished on page 1, not repeated
    assert [p["number"] for p in out["open_prs"]] == [1, 2]


@pytest.mark.skipif(sys.platform == "win32", reason="bin/setup is a POSIX Bash entry point")
def test_setup_script_end_to_end(tmp_path):
    """bin/setup on a fresh machine: clones, moves an old install aside, installs, verifies."""
    src = tmp_path / "src"
    shutil.copytree(ROOT, src, ignore=shutil.ignore_patterns(".git", ".xreview-logs", "dist", "__pycache__", ".pytest_cache"))
    git(src, "init", "-q", "-b", "main"); git(src, "config", "user.email", "t@t"); git(src, "config", "user.name", "t")
    git(src, "add", "."); git(src, "commit", "-qm", "base")
    bare = tmp_path / "sn8kesec" / "agentic-workflow.git"
    bare.parent.mkdir()
    git(tmp_path, "clone", "-q", "--bare", str(src), str(bare))
    home = tmp_path / "home"
    home.mkdir()
    old = home / "claude-skills"
    git(tmp_path, "clone", "-q", str(bare), str(old))  # an older install, clean
    env = {**os.environ, **profile_env(home), "CODEX_HOME": str(home / ".codex"), "SHELL": "/bin/bash",
           "PATH": "/usr/bin:/bin", "CLAUDE_SKILLS_REPO": str(bare), "CLAUDE_SKILLS_REPO_HTTPS": str(bare)}
    r = subprocess.run(["bash", str(src / "bin/setup")], capture_output=True, text=True, env=env, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    dest = home / ".claude-skills"
    assert os.readlink(home / ".local/bin/xreview") == str(dest / "bin/xreview")
    assert is_skill_link(home / ".agents/skills/cross-review")
    assert str(dest / "bin/refresh") in (home / ".claude/settings.json").read_text()
    assert not old.exists() and list(home.glob("claude-skills.retired-*"))
    r2 = subprocess.run(["bash", str(dest / "bin/setup")], capture_output=True, text=True, env=env, timeout=120)
    assert r2.returncode == 0 and "already installed" in r2.stdout  # rerunnable


@pytest.fixture
def setup_env(tmp_path):
    if sys.platform == "win32":
        pytest.skip("bin/setup is a POSIX Bash entry point")
    src = tmp_path / "src"
    shutil.copytree(ROOT, src, ignore=shutil.ignore_patterns(".git", ".xreview-logs", "dist", "__pycache__", ".pytest_cache"))
    git(src, "init", "-q", "-b", "main"); git(src, "config", "user.email", "t@t"); git(src, "config", "user.name", "t")
    git(src, "add", "."); git(src, "commit", "-qm", "base")
    bare = tmp_path / "sn8kesec" / "agentic-workflow.git"
    bare.parent.mkdir()
    git(tmp_path, "clone", "-q", "--bare", str(src), str(bare))
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, **profile_env(home), "CODEX_HOME": str(home / ".codex"), "SHELL": "/bin/bash",
           "PATH": "/usr/bin:/bin", "CLAUDE_SKILLS_REPO": str(bare), "CLAUDE_SKILLS_REPO_HTTPS": str(bare)}
    run = lambda script=src / "bin/setup", **extra: subprocess.run(["bash", str(script)], capture_output=True,
                                                                   text=True, env={**env, **extra}, timeout=120)
    return src, bare, home, run


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_setup_leaves_an_alias_of_the_install_clone_alone(setup_env):
    src, bare, home, run = setup_env
    git(home, "clone", "-q", str(bare), str(home / ".claude-skills"))
    (home / "claude-skills").symlink_to(home / ".claude-skills")
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (home / "claude-skills").is_symlink() and (home / ".claude-skills/bin/setup").exists()


def test_setup_refuses_a_lookalike_origin(setup_env):
    src, bare, home, run = setup_env
    evil = home.parent / "untrusted" / "sn8kesec" / "agentic-workflow-evil.git"
    evil.parent.mkdir(parents=True)
    git(home.parent, "clone", "-q", "--bare", str(bare), str(evil))
    git(home, "clone", "-q", str(evil), str(home / ".claude-skills"))
    r = run()
    assert r.returncode == 1 and "origin isn't sn8kesec/agentic-workflow" in r.stdout
    assert not (home / ".local/bin/xreview").exists()  # none of its code ran


def test_setup_fails_when_install_is_incomplete(setup_env):
    src, bare, home, run = setup_env
    (home / ".claude").mkdir()
    (home / ".claude/settings.json").write_text("{not json")
    r = run()
    assert r.returncode == 1 and "something was skipped" in r.stdout


def test_setup_leaves_an_old_install_it_cannot_check(setup_env):
    src, bare, home, run = setup_env
    old = home / "claude-skills"
    git(home, "clone", "-q", str(bare), str(old))
    (old / ".git/HEAD").write_text("garbage\n")  # git can't read it
    r = run()
    assert old.is_dir() and "left alone" in r.stdout


@pytest.mark.skipif(not shutil.which("gh", path="/usr/bin:/bin"), reason="needs gh on the default PATH")
def test_setup_falls_back_to_https(setup_env):
    src, bare, home, run = setup_env
    r = run(CLAUDE_SKILLS_REPO=str(home / "no-such-repo.git"))
    assert r.returncode == 0 and "cloned over HTTPS" in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize("local_state", ["other-origin", "linked-worktree", "stash", "detached"])
def test_setup_preserves_old_checkout_with_local_state(setup_env, local_state):
    src, bare, home, run = setup_env
    old = home / "claude-skills"
    git(home, "clone", "-q", str(bare), str(old))
    if local_state == "other-origin":
        git(old, "remote", "set-url", "origin", "https://github.com/other/repo.git")
    elif local_state == "linked-worktree":
        git(old, "worktree", "add", "--detach", str(home / "linked"))
    elif local_state == "stash":
        (old / "README.md").write_text("local work")
        git(old, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "stash")
    else:
        git(old, "checkout", "--detach")
        git(old, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "--allow-empty", "-m", "local detached commit")
    result = run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert old.is_dir() and not list(home.glob("claude-skills.retired-*"))
    if local_state == "linked-worktree":
        assert git(home / "linked", "status", "--porcelain") == ""


def test_setup_installs_into_custom_claude_config_and_default(setup_env):
    _, _, home, run = setup_env
    result = run(CLAUDE_CONFIG_DIR="~/alternate claude")
    assert result.returncode == 0, result.stdout + result.stderr
    for path in (home / "alternate claude", home / ".claude"):
        assert "SessionStart" in json.loads((path / "settings.json").read_text())["hooks"]
        assert "cross-review:start" in (path / "CLAUDE.md").read_text()


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_setup_works_when_the_install_clone_is_itself_a_link(setup_env):
    src, bare, home, run = setup_env
    real = home / "claude-skills"
    git(home, "clone", "-q", str(bare), str(real))
    (home / ".claude-skills").symlink_to(real)
    r = run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert real.is_dir() and not list(home.glob("claude-skills.retired-*"))  # never moved
    r2 = run()
    assert r2.returncode == 0, r2.stdout + r2.stderr  # and reruns pass verification


def test_setup_keeps_the_old_install_when_the_new_one_fails(setup_env):
    src, bare, home, run = setup_env
    old = home / "claude-skills"
    git(home, "clone", "-q", str(bare), str(old))
    (home / ".claude").mkdir()
    (home / ".claude/settings.json").write_text("{not json")  # makes install incomplete
    r = run()
    assert r.returncode == 1 and old.is_dir() and not list(home.glob("claude-skills.retired-*"))
    assert "not touching ~/claude-skills" in r.stdout


def trusted_codex_config(m, command):
    """config.toml as Codex leaves it after you trust the hook: its new tables sit before the end marker."""
    return ('model = "x"\n\n'
            f'{m.TOML_START}\n[[hooks.SessionStart]]\nmatcher = ""\n[[hooks.SessionStart.hooks]]\n'
            f'type = "command"\ncommand = {json.dumps(command)}\ntimeout = 15\n\n'
            '[hooks.state]\n\n[hooks.state."/x/.codex/config.toml:session_start:0:0"]\n'
            'trusted_hash = "sha256:abc"\nenabled = true\n\n[tui]\nscreen_reader_detection_done = true\n'
            f'{m.TOML_END}\n')


def test_codex_hook_trust_is_left_alone(inst):
    m, home = inst
    cfg = home / ".codex/config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(m.CODEX_LIMIT_LINE + "\n\n" + trusted_codex_config(m, m.refresh_command()), encoding="utf-8")
    before = cfg.read_text()
    assert m.plan_codex_hook(home) == ([], [])
    opt_out = home / ".local/share/tui-statusline/.claude-skills-disabled"  # the status line would add its own keys
    opt_out.parent.mkdir(parents=True)
    opt_out.write_text("off\n")
    m.main(["--apply"])
    assert cfg.read_text() == before


@pytest.mark.parametrize("no_tomllib", [False, True])
def test_codex_hook_update_keeps_what_codex_wrote_inside_the_markers(inst, monkeypatch, no_tomllib):
    m, home = inst
    cfg = home / ".codex/config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(trusted_codex_config(m, "/old/claude-skills/bin/refresh"))
    with monkeypatch.context() as mp:
        if no_tomllib:  # the macOS Python 3.9 path: the structural check decides
            import builtins
            real = builtins.__import__
            mp.setattr(builtins, "__import__", lambda n, *a, **k: (_ for _ in ()).throw(ModuleNotFoundError(n)) if n == "tomllib" else real(n, *a, **k))
            mp.setattr(m.shutil, "which", lambda exe: None)
        changes, refused = m.plan_codex_hook(home)
    assert refused == [] and len(changes) == 1
    changes[0][1]()
    text = cfg.read_text()
    assert 'trusted_hash = "sha256:abc"' in text and "screen_reader_detection_done = true" in text
    assert "/old/claude-skills" not in text and text.count(m.TOML_START) == text.count(m.TOML_END) == 1
    assert text.endswith(f'{m.TOML_START}\n[[hooks.SessionStart]]\nmatcher = ""\n[[hooks.SessionStart.hooks]]\n'
                         f'type = "command"\ncommand = {json.dumps(m.refresh_command())}\ntimeout = 15\n{m.TOML_END}\n')
    tomllib = pytest.importorskip("tomllib")
    data = tomllib.loads(text)
    assert data["model"] == "x" and data["tui"] == {"screen_reader_detection_done": True}
    assert [h["command"] for g in data["hooks"]["SessionStart"] for h in g["hooks"]] == [m.refresh_command()]
    assert data["hooks"]["state"]["/x/.codex/config.toml:session_start:0:0"]["enabled"] is True


def test_trust_survives_a_real_refresh_cycle(inst):
    """Codex trusts the hook (writing inside the markers), then refresh reinstalls: trust must survive."""
    m, home = inst
    m.main(["--apply"])
    cfg = home / ".codex/config.toml"
    text = cfg.read_text()
    end = text.index(m.TOML_END)
    cfg.write_text(text[:end] + '\n[hooks.state."/x:session_start:0:0"]\ntrusted_hash = "sha256:t"\nenabled = true\n' + text[end:])
    m.main(["--apply"])
    assert 'trusted_hash = "sha256:t"' in cfg.read_text()


def test_hook_update_keeps_multiline_values_exactly(inst):
    m, home = inst
    cfg = home / ".codex/config.toml"
    cfg.parent.mkdir(parents=True)
    body = 'developer_instructions = """first\n\n\n\nlast"""\n\n\n\nmodel = "x"\n'
    cfg.write_text(body + "\n" + trusted_codex_config(m, "/old/claude-skills/bin/refresh").replace('model = "x"\n\n', ""))
    m.main(["--apply"])
    text = cfg.read_text()
    assert text.startswith(m.CODEX_LIMIT_LINE + "\n\n" + body)  # untouched, blank lines and all
    tomllib = pytest.importorskip("tomllib")
    assert tomllib.loads(text)["developer_instructions"] == "first\n\n\n\nlast"


def test_a_comment_inside_the_block_never_leaves_two_hooks(inst):
    m, home = inst
    cfg = home / ".codex/config.toml"
    cfg.parent.mkdir(parents=True)
    old = trusted_codex_config(m, "/old/claude-skills/bin/refresh").replace(
        f"{m.TOML_START}\n", f"{m.TOML_START}\n# my note about this hook\n")
    cfg.write_text(old)
    m.main(["--apply"])
    text = cfg.read_text()
    assert "# my note about this hook" in text and 'trusted_hash = "sha256:abc"' in text
    assert text.count(m.refresh_command()) == 1 and "/old/claude-skills" not in text


def test_hand_edited_leftover_hook_is_refused_not_duplicated(inst):
    m, home = inst
    cfg = home / ".codex/config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(f'{m.TOML_START}\n[[hooks.SessionStart]]\nmatcher = ""\n[tui]\nx = 1\n'
                   '[[hooks.SessionStart.hooks]]\ntype = "command"\ncommand = "/old/claude-skills/bin/refresh"\n'
                   f'timeout = 15\n{m.TOML_END}\n')
    before = cfg.read_text()
    changes, refused = m.plan_codex_hook(home)
    assert changes == [] and "still there" in refused[0]
    assert cfg.read_text() == before


@pytest.mark.parametrize("command_line", [
    "command = '/home/u/.claude-skills/bin/refresh'",
    "command = \"'/Users/a b/.claude-skills/bin/refresh'\"",
    "command = '''/home/u/.claude-skills/bin/refresh'''",
])
def test_leftover_hook_is_found_whatever_the_quoting(inst, command_line):
    m, home = inst
    cfg = home / ".codex/config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text('[[hooks.SessionStart]]\nmatcher = ""\n[[hooks.SessionStart.hooks]]\ntype = "command"\n'
                   + command_line + "\n")
    changes, refused = m.plan_codex_hook(home)
    assert changes == [] and refused, refused


def test_writing_rules_are_written_without_frontmatter_and_updated_in_place(inst):
    m, home = inst
    m.main(["--apply"])
    body = (ROOT / "plugins/my-skills/skills/writing-rules/SKILL.md").read_text().split("\n---\n", 1)[1]
    for t in m.TARGETS:
        text = t.read_text()
        assert body.strip() in text and "description:" not in text
        assert text.index("## Cross-review") < text.index(m.W_START)
        t.write_text(text.replace("Sentence construction", "stale text") + "\n## Mine\nkeep me\n")
    m.main(["--apply"])
    for t in m.TARGETS:
        text = t.read_text()
        assert body.strip() in text and "stale text" not in text and text.endswith("## Mine\nkeep me\n")
        assert text.count(m.W_START) == 1


def test_writing_rules_text_is_the_approved_text():
    # The user's rule text must not change without the user's say-so; update this digest only with their approval.
    # It covers everything bin/install copies: the whole body after the frontmatter.
    s = (ROOT / "plugins/my-skills/skills/writing-rules/SKILL.md").read_text()
    body = re.sub(r"\A---\n.*?\n---\n", "", s, flags=re.S)
    assert body != s and hashlib.sha256(body.encode()).hexdigest() == "b5b91f23910ecf02e35ac29fbcf05d6711916b4b0dd1eb74203059b07ce33a56"


def test_codex_agents_md_over_the_instruction_limit_is_reported(inst, capsys):
    m, home = inst
    (home / ".codex").mkdir()
    # The fixture plus the managed rules should fit the configured limit.
    (home / ".codex/AGENTS.md").write_text("x" * 17500 + "\n")
    (home / ".codex/config.toml").write_text("project_doc_max_bytes = 32768\n")  # the user's own choice is kept
    assert m.main(["--apply"]) == 3
    assert "over Codex's project_doc_max_bytes (32768)" in capsys.readouterr().out
    (home / ".codex/config.toml").write_text("project_doc_max_bytes = 65536\n")
    assert m.main(["--apply"]) == 0
    assert "project_doc_max_bytes" not in capsys.readouterr().out


def test_codex_instruction_limit_is_raised_only_when_unset_and_needed(inst, capsys):
    m, home = inst
    (home / ".codex").mkdir()
    config = home / ".codex/config.toml"
    config.write_text('model = "x"\n\n[tui]\nstatus_line = []\n')
    assert m.main(["--apply"]) == 0
    text = config.read_text()
    assert text.startswith('project_doc_max_bytes = 65536\n\nmodel = "x"\n') and text.count("project_doc_max_bytes") == 1
    assert m.codex_doc_limit(home) == 65536 and m.TOML_START in text
    assert "so Codex reads all of AGENTS.md" not in capsys.readouterr().out.split("add the session-start")[0]
    assert m.main(["--apply"]) == 0 and config.read_text() == text
    # Already has the hook: the limit is still added, alone.
    config.write_text(text.replace("project_doc_max_bytes = 65536\n\n", ""))
    assert m.main(["--apply"]) == 0 and config.read_text() == text
    # A comment or a table key that mentions the name is not a setting.
    config.write_text('# project_doc_max_bytes defaults to 32768\nmodel = "x"\n\n[x]\nproject_doc_max_bytes = 1\n')
    assert m.main(["--apply"]) == 0 and m.codex_doc_limit(home) == 65536
    assert config.read_text().startswith("project_doc_max_bytes = 65536\n\n# project_doc_max_bytes defaults")
    # Past 64 KiB the installer reports instead of raising the limit further.
    config.unlink()
    (home / ".codex/AGENTS.md").write_text("x" * 70000 + "\n")
    assert m.main(["--apply"]) == 3
    output = capsys.readouterr().out
    assert "over Codex's project_doc_max_bytes (32768)" in output
    assert f"set project_doc_max_bytes = {(home / '.codex/AGENTS.md').stat().st_size}" in output
    assert "project_doc_max_bytes" not in config.read_text()


@pytest.mark.parametrize("no_tomllib", [False, True])
@pytest.mark.parametrize("line, limit", [("project_doc_max_bytes = 16384", 16384), ("  project_doc_max_bytes = 16384", 16384),
                                         ("project_doc_max_bytes = 65_536", 65536), ("project_doc_max_bytes = +16384", 16384),
                                         ("\"project_doc_max_bytes\" = 16384", 16384), ("project_doc_max_bytes = 0", 0),
                                         ("model = \"x\"", 32768), ("[x]\nproject_doc_max_bytes = 1", 32768)])
def test_codex_doc_limit_reads_top_level_toml(inst, monkeypatch, line, limit, no_tomllib):
    m, home = inst
    if no_tomllib:
        monkeypatch.setitem(sys.modules, "tomllib", None)  # makes "import tomllib" fail, as on Python 3.9
    (home / ".codex").mkdir()
    (home / ".codex/config.toml").write_text(line + "\n")
    assert m.codex_doc_limit(home) == limit


@pytest.mark.parametrize("no_tomllib", [False, True])
def test_codex_doc_limit_that_cant_be_read_is_reported(inst, monkeypatch, capsys, no_tomllib):
    m, home = inst
    if no_tomllib:
        monkeypatch.setitem(sys.modules, "tomllib", None)
    (home / ".codex").mkdir()
    (home / ".codex/config.toml").write_text("project_doc_max_bytes = { nope = 1 }\n")
    assert m.codex_doc_limit(home) is None
    m.main(["--apply"])
    assert "can't read project_doc_max_bytes" in capsys.readouterr().out


def test_agents_md_rule_is_synced_between_cross_review_and_writing_rules(inst):
    m, home = inst
    m.main(["--apply"])
    agents_rule = (ROOT / "global/agents-md-rule.md").read_text().strip()
    approval_rule = (ROOT / "global/approval-context-rule.md").read_text().strip()
    for t in m.TARGETS:
        text = t.read_text()
        assert agents_rule in text and approval_rule in text
        assert (ROOT / "global/workflow-rule.md").read_text().strip() in text
        assert (ROOT / "global/release-milestone-rule.md").read_text().strip() in text
        assert (ROOT / "global/handoff-decisions-rule.md").read_text().strip() in text
        assert (ROOT / "global/agent-output-rule.md").read_text().strip() in text
        assert (ROOT / "global/t3-access-rule.md").read_text().strip() in text
        assert m.skill_body(m.CLARIFY).strip() in text
        assert text.index(m.START) < text.index(m.A_START) < text.index(m.P_START) < text.index(m.F_START) < text.index(m.W_START)


def test_approval_rule_upgrade_inserts_before_writing_rules_and_user_tail(inst):
    m, home = inst
    rule = (ROOT / "global/cross-review-rule.md").read_text()
    agents_rule = (ROOT / "global/agents-md-rule.md").read_text()
    writing = m.WRITING.read_text().split("\n---\n", 1)[1]
    legacy = m.with_block(m.with_block(m.with_block("", rule), agents_rule, m.A_START, m.A_END), writing, m.W_START, m.W_END) + "\n## Trailing user note\nkeep at bottom\n"
    for t in m.TARGETS:
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text(legacy)
    assert m.main(["--apply"]) == 0
    for t in m.TARGETS:
        text = t.read_text()
        assert text.index(m.START) < text.index(m.A_START) < text.index(m.P_START) < text.index(m.F_START) < text.index(m.W_START) < text.index("## Trailing user note")
        assert text.endswith("## Trailing user note\nkeep at bottom\n")


def test_workflow_rule_upgrade_inserts_before_writing_rules_and_is_removed_cleanly(inst):
    m, home = inst
    assert m.main(["--apply"]) == 0
    for t in m.TARGETS:
        before = t.read_text()
        t.write_text(m.without_block(before, m.F_START, m.F_END) + "\n## Trailing user note\nkeep at bottom\n")
    assert m.main(["--apply"]) == 0
    for t in m.TARGETS:
        text = t.read_text()
        assert text.count(m.F_START) == 1 and text.index(m.P_START) < text.index(m.F_START) < text.index(m.W_START)
        assert text.endswith("## Trailing user note\nkeep at bottom\n")
        assert m.strip_rule_blocks(text).strip() == "## Trailing user note\nkeep at bottom"
    assert len((ROOT / "global/workflow-rule.md").read_bytes()) < 3500


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_antigravity_plugin_sync_split_opt_out_and_jail_noop(inst, monkeypatch):
    m, home = inst
    other_plugin = home / ".gemini/config/plugins/modern-web-guidance-plugin"
    other_plugin.mkdir(parents=True)
    (other_plugin / "plugin.json").write_text('{"name": "modern-web-guidance-plugin"}\n')

    # Inside Jail containers, Antigravity plugin sync is a no-op.
    with monkeypatch.context() as mp:
        mp.setenv("JAIL", "1")
        m.main(["--apply"])
    plugin_dir = home / ".gemini/config/plugins/claude-skills"
    assert not plugin_dir.exists()

    # On a host with ~/.gemini, bin/install creates plugin.json, always_on rules and skill symlinks.
    monkeypatch.delenv("JAIL", raising=False)
    m.main(["--apply"])
    manifest = json.loads((plugin_dir / "plugin.json").read_text())
    assert manifest["managedBy"] == "sn8kesec/agentic-workflow"
    for rname in ("cross-review.md", "agents-md.md", "approval-context.md", "workflow.md"):
        rpath = plugin_dir / "rules" / rname
        assert rpath.is_file() and rpath.read_text().startswith("---\ntrigger: always_on\n---\n")
        assert len(rpath.read_bytes()) <= 24000
    # The writing rules sit near the 24,000-byte limit, so they may install as one file or as parts.
    writing_files = sorted((plugin_dir / "rules").glob("writing-rules*.md"))
    assert writing_files and all(len(f.read_bytes()) <= 24000 for f in writing_files)
    assert all(f.read_text().startswith("---\ntrigger: always_on\n---\n") for f in writing_files)
    writing_text = "".join(f.read_text() for f in writing_files)
    writing_body = re.sub(r"\A---\n.*?\n---\n", "", (ROOT / "plugins/my-skills/skills/writing-rules/SKILL.md").read_text(), flags=re.S)
    assert all(block in writing_text for block in writing_body.strip().split("\n\n"))
    release_rule = (ROOT / "global/release-milestone-rule.md").read_text().strip()
    assert release_rule in (plugin_dir / "rules/workflow.md").read_text()
    assert (ROOT / "global/handoff-decisions-rule.md").read_text().strip() in (plugin_dir / "rules/workflow.md").read_text()
    assert (ROOT / "global/agent-output-rule.md").read_text().strip() in (plugin_dir / "rules/workflow.md").read_text()
    assert (ROOT / "global/t3-access-rule.md").read_text().strip() in (plugin_dir / "rules/workflow.md").read_text()
    assert m.skill_body(m.CLARIFY).strip() in (plugin_dir / "rules/workflow.md").read_text()
    for sname in skill_names():
        assert os.readlink(plugin_dir / "skills" / sname) == str(ROOT / "plugins/my-skills/skills" / sname)

    # Oversized rules split cleanly under 24,000 bytes (including single long multibyte lines) and clean up stale parts.
    huge = "\n\n".join(f"## Section {i}\n" + ("word " * 1200) for i in range(6)) + "\n\n" + ("é" * 13000)
    parts = m.split_agy_rule("writing-rules", huge, max_bytes=24000)
    assert len(parts) >= 2 and all(len(v.encode("utf-8")) <= 24000 for v in parts.values())
    stale_part = plugin_dir / "rules/writing-rules-part9.md"
    stale_part.write_text("---\ntrigger: always_on\n---\nold\n")
    m.main(["--apply"])
    assert not stale_part.exists()
    # Upgrading from the old layout (one writing-rules.md plus a stale part) to parts removes both in one install.
    single, desired = plugin_dir / "rules/writing-rules.md", m.split_agy_rule("writing-rules", writing_body)
    if "writing-rules.md" not in desired:
        for f in (plugin_dir / "rules").glob("writing-rules*.md"):
            f.unlink()
        single.write_text("---\ntrigger: always_on\n---\nold\n")
        stale_part.write_text("---\ntrigger: always_on\n---\nold\n")
        m.main(["--apply"])
        assert not single.exists() and not stale_part.exists()
        assert all((plugin_dir / "rules" / n).is_file() for n in desired)
    # A one-line heading stays with the bullets after it, so no part ends on a bare heading.
    for text in desired.values():
        assert not m._is_heading_line(text.strip().split("\n\n")[-1])
    split = m.split_agy_rule("w", "## Top\n\n" + "x " * 50 + "\n\nLast section\n\n* `" + "y " * 40 + "`", max_bytes=27 + 1 + 140)
    assert any(v.split("---\n\n", 1)[1].startswith("Last section\n\n* `") for v in split.values())
    split = m.split_agy_rule("w", "## Top\n\n" + "x " * 50 + "\n\n## Parent\n\n### Child\n\n" + "y " * 40, max_bytes=27 + 1 + 140)
    assert any(v.split("---\n\n", 1)[1].startswith("## Parent\n\n### Child\n\ny ") for v in split.values())

    # Symlinked rules/ or skills/ subdirectories are refused rather than followed outside the plugin folder.
    shutil.rmtree(plugin_dir / "rules")
    outside_dir = home / "outside-rules"
    outside_dir.mkdir()
    (plugin_dir / "rules").symlink_to(outside_dir)
    assert m.main(["--apply"]) == 3
    assert list(outside_dir.iterdir()) == []
    (plugin_dir / "rules").unlink()
    m.main(["--apply"])

    # --uninstall-optional removes only claude-skills and records persistent opt-out; other plugins stay intact.
    assert m.main(["--uninstall-optional", "--apply"]) == 0
    assert not plugin_dir.exists()
    assert (home / ".gemini/config/.claude-skills-disabled").is_file()
    assert (other_plugin / "plugin.json").is_file()
    m.main(["--apply"])
    assert not plugin_dir.exists()  # stays opted out across refreshes

    # --enable-optional clears opt-out and restores the plugin.
    assert m.main(["--enable-optional", "--apply"]) == 0
    assert plugin_dir.is_dir() and not (home / ".gemini/config/.claude-skills-disabled").exists()


def test_antigravity_plugin_leaves_unowned_directory_alone(inst, capsys):
    m, home = inst
    plugin_dir = home / ".gemini/config/plugins/claude-skills"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "plugin.json").write_text('{"name": "claude-skills", "author": "someone-else"}\n')
    assert m.main(["--apply"]) == 3
    assert "isn't managed by claude-skills" in capsys.readouterr().out
    assert not (plugin_dir / "rules").exists()


def test_opencode_rules_sync_opt_out_jail_and_uninstall(inst, monkeypatch, capsys):
    m, home = inst
    oc_dir = home / ".config/opencode"
    oc_agents = oc_dir / "AGENTS.md"
    opt_out = oc_dir / ".claude-skills-disabled"

    # Without ~/.config/opencode or opencode on PATH, OpenCode rules stay untouched.
    assert m.main(["--apply"]) == 0
    assert not oc_agents.exists()

    # Inside Jail containers, OpenCode rules sync is a no-op even when the dir exists.
    oc_dir.mkdir(parents=True)
    with monkeypatch.context() as mp:
        mp.setenv("JAIL", "1")
        assert m.main(["--apply"]) == 0
    assert not oc_agents.exists()

    # On a host with ~/.config/opencode, bin/install writes managed blocks and ignores Codex's 32 KiB limit.
    oc_agents.write_text("# My OpenCode notes\n" + ("y" * 40000) + "\n")
    assert m.main(["--apply"]) == 0
    out = capsys.readouterr().out
    assert "over Codex's project_doc_max_bytes" not in out
    text = oc_agents.read_text()
    assert text.startswith("# My OpenCode notes\n")
    assert (ROOT / "global/release-milestone-rule.md").read_text().strip() in text
    assert (ROOT / "global/handoff-decisions-rule.md").read_text().strip() in text
    assert (ROOT / "global/agent-output-rule.md").read_text().strip() in text
    assert (ROOT / "global/t3-access-rule.md").read_text().strip() in text
    assert m.skill_body(m.CLARIFY).strip() in text
    assert text.index(m.START) < text.index(m.A_START) < text.index(m.P_START) < text.index(m.W_START)
    assert (oc_dir / "AGENTS.md.claude-skills-backup").is_file()

    # Idempotent on rerun.
    before = text
    assert m.main(["--apply"]) == 0
    assert oc_agents.read_text() == before

    # --uninstall-optional strips only our managed blocks, preserves user text, and records opt-out.
    assert m.main(["--uninstall-optional", "--apply"]) == 0
    assert oc_agents.read_text() == "# My OpenCode notes\n" + ("y" * 40000) + "\n"
    assert opt_out.is_file()
    assert m.main(["--apply"]) == 0
    assert m.START not in oc_agents.read_text()

    # --enable-optional clears opt-out and restores managed blocks; uninstalling a purely managed file removes it.
    oc_agents.unlink()
    assert m.main(["--enable-optional", "--apply"]) == 0
    assert oc_agents.is_file() and not opt_out.exists()
    assert m.main(["--uninstall-optional", "--apply"]) == 0
    assert not oc_agents.exists()
    assert (oc_dir / "AGENTS.md.claude-skills-backup").is_file()


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_opencode_rules_config_dir_precedence_and_safety(inst, monkeypatch, capsys):
    m, home = inst
    # Relative XDG_CONFIG_HOME is ignored per XDG spec; relative OPENCODE_CONFIG_DIR is refused.
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative/path")
    assert m.opencode_config_dir(home) == (home / ".config/opencode", None)

    monkeypatch.setenv("OPENCODE_CONFIG_DIR", ".")
    assert m.opencode_config_dir(home)[0] is None
    assert m.main(["--apply"]) == 3
    assert "must be an absolute path" in capsys.readouterr().out
    monkeypatch.delenv("OPENCODE_CONFIG_DIR")

    xdg_dir = home / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_dir))
    assert m.opencode_config_dir(home) == (xdg_dir / "opencode", None)

    custom_dir = home / "custom-oc"
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(custom_dir))
    assert m.opencode_config_dir(home) == (custom_dir, None)

    # Presence of opencode binary on PATH triggers install even before config dir exists.
    fake_bin = home / ".local/bin"
    fake_bin.mkdir(parents=True, exist_ok=True)
    fake_oc = fake_bin / "opencode"
    fake_oc.write_text("#!/bin/sh\n")
    fake_oc.chmod(0o755)
    assert m.main(["--apply"]) == 0
    assert (custom_dir / "AGENTS.md").is_file()

    # Non-regular AGENTS.md (directory or FIFO) is refused cleanly with exit 3 without hanging.
    (custom_dir / "AGENTS.md").unlink()
    (custom_dir / "AGENTS.md").mkdir()
    assert m.main(["--apply"]) == 3
    assert "isn't a regular file" in capsys.readouterr().out
    (custom_dir / "AGENTS.md").rmdir()

    os.mkfifo(custom_dir / "AGENTS.md")
    assert m.main(["--apply"]) == 3
    assert "isn't a regular file" in capsys.readouterr().out
    (custom_dir / "AGENTS.md").unlink()

    # Shared Codex target (OPENCODE_CONFIG_DIR == CODEX_HOME) is refused on install and uninstall without writing opt-out into Codex.
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(home / ".codex"))
    codex_agents = home / ".codex/AGENTS.md"
    before_codex = codex_agents.read_text()
    assert m.main(["--apply"]) == 3
    assert "resolves to an existing managed target" in capsys.readouterr().out
    assert m.main(["--uninstall-optional", "--apply"]) == 3
    assert codex_agents.read_text() == before_codex
    assert not (home / ".codex/.claude-skills-disabled").exists()
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(custom_dir))

    # Symlinked AGENTS.md with managed-only content is refused on uninstall without recording opt-out or emptying the referent.
    real_target = home / "dotfiles-opencode-agents.md"
    real_target.write_text("")
    (custom_dir / "AGENTS.md").symlink_to(real_target)
    assert m.main(["--enable-optional", "--apply"]) == 0
    assert m.START in real_target.read_text()
    assert m.main(["--uninstall-optional", "--apply"]) == 3
    assert "symlink with only managed blocks" in capsys.readouterr().out
    assert m.START in real_target.read_text()
    assert not (custom_dir / ".claude-skills-disabled").exists()
    (custom_dir / "AGENTS.md").unlink()

    # Record opt-out cleanly, then verify failed --enable-optional (validation failure or write error) preserves it.
    assert m.main(["--uninstall-optional", "--apply"]) == 0
    opt_out = custom_dir / ".claude-skills-disabled"
    assert opt_out.is_file()
    (custom_dir / "AGENTS.md").mkdir()
    assert m.main(["--enable-optional", "--apply"]) == 3
    assert opt_out.is_file()
    (custom_dir / "AGENTS.md").rmdir()

    def failing_write(path, old, new):
        if path == custom_dir / "AGENTS.md":
            raise OSError("disk full")
        return real_write(path, old, new)
    real_write = m.atomic_write
    monkeypatch.setattr(m, "atomic_write", failing_write)
    assert m.main(["--enable-optional", "--apply"]) == 3
    assert opt_out.is_file()
    monkeypatch.setattr(m, "atomic_write", real_write)

    # Symlink loop at AGENTS.md is refused cleanly without crashing install.
    (custom_dir / "AGENTS.md").symlink_to(custom_dir / "AGENTS.md")
    assert m.main(["--enable-optional", "--apply"]) == 3
    (custom_dir / "AGENTS.md").unlink()

    # Shared Codex target stays a no-op (exit 0) when inside Jail (with no opt-out present).
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(home / ".codex"))
    assert not (home / ".codex/.claude-skills-disabled").exists()
    with monkeypatch.context() as mp:
        mp.setenv("JAIL", "1")
        assert m.main(["--apply"]) == 0
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(custom_dir))

    # atomic_remove removes AGENTS.md cleanly for both a hard-linked backup and a symlinked backup (never leaving a dangling backup).
    assert m.main(["--enable-optional", "--apply"]) == 0
    agents_file = custom_dir / "AGENTS.md"
    backup_file = custom_dir / "AGENTS.md.claude-skills-backup"
    backup_file.unlink(missing_ok=True)
    os.link(agents_file, backup_file)
    assert m.main(["--uninstall-optional", "--apply"]) == 0
    assert not agents_file.exists() and backup_file.is_file()

    assert m.main(["--enable-optional", "--apply"]) == 0
    backup_file.unlink(missing_ok=True)
    backup_file.symlink_to(agents_file)
    assert m.main(["--uninstall-optional", "--apply"]) == 0
    assert not agents_file.exists() and backup_file.is_file() and not backup_file.is_symlink()


def test_inventory_detects_legacy_instruction_files_and_oversized_agents_md(tmp_path, monkeypatch):
    inv = load_inventory()
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/CLAUDE.md").write_text("stub\n")
    (tmp_path / "CLAUDE.local.md").write_text("local\n")
    (tmp_path / "AGENTS.md").write_text("x" * 25000)

    def fake_run(*cmd, cwd=None):
        if "rev-parse" in cmd:
            return str(tmp_path)
        if "ls-files" in cmd:
            return ".claude/CLAUDE.md\nAGENTS.md\nsrc/app.py"
        return ""

    monkeypatch.setattr(inv, "run", fake_run)
    out = inv.local(str(tmp_path), "main")
    assert out["legacy_instruction_files"] == [".claude/CLAUDE.md"]
    assert out["untracked_local_instruction_files"] == ["CLAUDE.local.md"]
    assert out["oversized_agents_md"] == [{"path": "AGENTS.md", "bytes": 25000}]


def test_codex_limit_is_added_without_a_toml_parser_next_to_a_custom_hook(inst, monkeypatch):
    m, home = inst
    cfg = home / ".codex/config.toml"
    cfg.parent.mkdir(parents=True)
    custom = '\n[[hooks.PreToolUse]]\nmatcher = ""\n'
    cfg.write_text(trusted_codex_config(m, m.refresh_command()) + custom, encoding="utf-8")
    import builtins
    real = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", lambda n, *a, **k: (_ for _ in ()).throw(ModuleNotFoundError(n)) if n == "tomllib" else real(n, *a, **k))
    monkeypatch.setattr(m.shutil, "which", lambda exe: None)
    before = cfg.read_text()
    assert m.main(["--apply"]) == 0
    assert cfg.read_text() == m.CODEX_LIMIT_LINE + "\n\n" + before
    assert m.codex_doc_limit(home) == 65536


@pytest.mark.parametrize("line, raised", [('model = "project_doc_max_bytes"', True),
                                          ('"project_doc_max_\\u0062ytes" = 32768', False),
                                          ('note = """\n[x]\n"""\nproject_doc_max_bytes = 32768', False)])
def test_codex_limit_without_a_toml_parser_is_added_only_when_surely_unset(inst, monkeypatch, capsys, line, raised):
    m, home = inst
    cfg = home / ".codex/config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(line + "\n")
    import builtins
    real = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", lambda n, *a, **k: (_ for _ in ()).throw(ModuleNotFoundError(n)) if n == "tomllib" else real(n, *a, **k))
    monkeypatch.setattr(m.shutil, "which", lambda exe: None)
    assert m.main(["--apply"]) == (0 if raised else 3)
    assert cfg.read_text().startswith(m.CODEX_LIMIT_LINE) is raised
    assert ("over Codex's project_doc_max_bytes" in capsys.readouterr().out) is not raised


# ---- status line ----------------------------------------------------------------

def statusline_command(home):
    if sys.platform == "win32":
        module = load("win_status_install", ROOT / "bin/install")
        return module.platform.python_command(home / ".local/share/tui-statusline/statusline.py", "--vendor", "claude")
    return f"sh {home / '.local/share/tui-statusline/terminal-statusline.sh'} --vendor claude"


def test_install_sets_up_the_status_line_once(inst, capsys):
    m, home = inst
    assert m.main(["--apply", "--quiet"]) == 0
    target = home / ".local/share/tui-statusline"
    assert (target / "statusline.py").read_bytes() == (ROOT / "extras/tui-statusline/statusline.py").read_bytes()
    assert (target / "model-catalog.json").is_file()
    data = json.loads((home / ".claude/settings.json").read_text())
    assert data["statusLine"] == {"type": "command", "command": statusline_command(home)}
    assert data["hooks"]["SessionStart"]  # the hook written in the same run is still there
    capsys.readouterr()
    assert m.main(["--quiet"]) == 0
    # nothing left to do (without Python 3.11 the Codex part is skipped with a note instead)
    assert all(line.startswith("note: Codex status line left alone") for line in capsys.readouterr().out.splitlines())


def test_codex_status_line_is_not_rewritten_on_every_run(inst, capsys):
    pytest.importorskip("tomllib")
    m, home = inst
    (home / ".codex").mkdir()
    (home / ".codex/config.toml").write_text('model = "x"\n')
    m.main(["--apply", "--quiet"])
    capsys.readouterr()
    m.main([])
    assert "would set the Codex status line" not in capsys.readouterr().out


def test_install_updates_a_stale_status_line_copy(inst):
    m, home = inst
    m.main(["--apply", "--quiet"])
    script = home / ".local/share/tui-statusline/statusline.py"
    script.write_text("old\n")
    catalog = home / ".local/share/tui-statusline/model-catalog.json"
    catalog.write_text('{"mine": 1}\n')
    m.main(["--apply", "--quiet"])
    assert script.read_bytes() == (ROOT / "extras/tui-statusline/statusline.py").read_bytes()
    assert catalog.read_text() == '{"mine": 1}\n'  # the model catalog is the user's to edit


def test_a_status_line_you_chose_is_kept_with_a_note(inst, capsys):
    m, home = inst
    (home / ".claude").mkdir()
    (home / ".claude/settings.json").write_text(json.dumps({"statusLine": {"type": "command", "command": "my-line"}}))
    assert m.main(["--apply"]) == 0
    assert "note: Claude Code status line left alone" in capsys.readouterr().out
    assert json.loads((home / ".claude/settings.json").read_text())["statusLine"]["command"] == "my-line"


def test_codex_status_line_is_set_when_codex_is_present(inst):
    pytest.importorskip("tomllib")
    m, home = inst
    (home / ".codex").mkdir()
    (home / ".codex/config.toml").write_text('model = "x"\n')
    assert m.main(["--apply", "--quiet"]) in (0, 3)
    text = (home / ".codex/config.toml").read_text()
    assert 'status_line = ["model-with-reasoning"' in text and 'model = "x"' in text and "claude-skills:hooks:start" in text


def test_status_line_opt_out_removes_ours_and_back_in(inst):
    m, home = inst
    m.main(["--apply", "--quiet"])
    assert "statusLine" in json.loads((home / ".claude/settings.json").read_text())
    m.main(["--uninstall-optional", "--apply", "--quiet"])
    assert (home / ".local/share/tui-statusline/.claude-skills-disabled").is_file()
    m.main(["--apply", "--quiet"])
    assert "statusLine" not in json.loads((home / ".claude/settings.json").read_text())
    m.main(["--enable-optional", "--apply", "--quiet"])
    assert json.loads((home / ".claude/settings.json").read_text())["statusLine"]["command"] == statusline_command(home)


def test_status_line_with_your_own_arguments_is_kept(inst, capsys):
    m, home = inst
    (home / ".claude").mkdir()
    mine = statusline_command(home) + " --compact"
    (home / ".claude/settings.json").write_text(json.dumps({"statusLine": {"type": "command", "command": mine}}))
    assert m.main(["--apply"]) == 0
    assert json.loads((home / ".claude/settings.json").read_text())["statusLine"]["command"] == mine
    assert "has its own status line; kept" in capsys.readouterr().out


@pytest.mark.parametrize("tool,path,text", [
    ("grok", ".grok/config.toml", '[ui.status_line]\ntype = "disabled"\n'),
    ("codex", ".codex/config.toml", '[tui]\nstatus_line = ["model"]\n'),
])
def test_a_toml_status_line_you_chose_is_kept(inst, capsys, tool, path, text):
    pytest.importorskip("tomllib")
    m, home = inst
    cfg = home / path
    cfg.parent.mkdir(parents=True)
    cfg.write_text(text)
    assert m.main(["--apply"]) == 0
    assert "has its own status line; kept" in capsys.readouterr().out
    assert ('type = "disabled"' if tool == "grok" else 'status_line = ["model"]') in cfg.read_text()


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_no_tool_points_at_a_status_line_that_failed_to_install(inst, capsys):
    m, home = inst
    target = home / ".local/share/tui-statusline"
    target.mkdir(parents=True)
    (target / "terminal-statusline.sh").symlink_to(home / "nowhere")  # the bundle copy refuses a symlink
    assert m.main(["--apply"]) == 3
    out = capsys.readouterr().out
    assert "skipped: install the status line" in out and "isn't installed" in out
    assert "statusLine" not in json.loads((home / ".claude/settings.json").read_text())


def test_without_a_toml_parser_a_new_grok_config_is_still_written(inst, monkeypatch, capsys):
    m, home = inst
    (home / ".grok").mkdir()
    monkeypatch.setattr(m, "statusline_installer", lambda real=m.statusline_installer: _no_toml(real()))
    assert m.main(["--apply"]) == 0
    assert 'type = "command"' in (home / ".grok/config.toml").read_text()


def _no_toml(sl):
    sl.parse_toml = lambda text: None
    return sl


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_no_tool_is_set_when_part_of_the_copy_failed(inst, capsys):
    m, home = inst
    target = home / ".local/share/tui-statusline"
    target.mkdir(parents=True)
    shutil.copy2(ROOT / "extras/tui-statusline/terminal-statusline.sh", target / "terminal-statusline.sh")
    (target / "statusline.py").symlink_to(home / "nowhere")
    assert m.main(["--apply"]) == 3
    assert "isn't installed" in capsys.readouterr().out
    assert "statusLine" not in json.loads((home / ".claude/settings.json").read_text())


def test_antigravity_status_line_turned_off_is_yours(inst, monkeypatch):
    m, home = inst
    agy = home / ".gemini/antigravity-cli/settings.json"
    agy.parent.mkdir(parents=True)
    off = {"type": "command", "enabled": False, "stack_with_default": False,
           "command": f"sh {home / '.local/share/tui-statusline/terminal-statusline.sh'} --vendor agy"}
    agy.write_text(json.dumps({"statusLine": off}))
    m.main(["--apply", "--quiet"])
    assert json.loads(agy.read_text())["statusLine"] == off
    m.main(["--uninstall-optional", "--apply", "--quiet"])
    assert json.loads(agy.read_text())["statusLine"] == off


def test_unreadable_settings_are_a_note(inst, capsys):
    m, home = inst
    (home / ".gemini/antigravity-cli/settings.json").mkdir(parents=True)
    assert m.main(["--apply"]) == 0
    assert "Antigravity status line left alone" in capsys.readouterr().out


def test_codex_colours_turned_off_stay_off(inst):
    pytest.importorskip("tomllib")
    m, home = inst
    m.main(["--apply", "--quiet"])
    cfg = home / ".codex/config.toml"
    cfg.write_text(cfg.read_text().replace("status_line_use_colors = true", "status_line_use_colors = false"))
    m.main(["--apply", "--quiet"])
    assert "status_line_use_colors = false" in cfg.read_text()


def test_codex_legacy_statusline_is_migrated_without_resetting_colors(inst):
    tomllib = pytest.importorskip("tomllib")
    m, home = inst
    cfg = home / ".codex/config.toml"
    cfg.parent.mkdir()
    cfg.write_text('[tui]\nstatus_line = ["context-used", "model-with-reasoning", "five-hour-limit", "weekly-limit", '
                   '"thread-title", "thread-id", "current-dir", "git-branch"]\nstatus_line_use_colors = false\n')
    m.main(["--apply", "--quiet"])
    tui = tomllib.loads(cfg.read_text())["tui"]
    assert tui["status_line"] == ["model-with-reasoning", "context-used", "five-hour-limit", "weekly-limit", "project-name", "git-branch"]
    assert tui["status_line_use_colors"] is False


def test_setup_ignores_git_dir_when_checking_dirty_old_checkout(setup_env):
    _, bare, home, run = setup_env
    old, clean = home / "claude-skills", home / "clean"
    for path in (old, clean):
        git(home, "clone", "-q", str(bare), str(path))
    git(clean, "config", "core.worktree", str(clean))
    (old / "README.md").write_text("uncommitted work")
    result = run(GIT_DIR=str(clean / ".git"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "has local changes" in result.stdout
    assert (old / "README.md").read_text() == "uncommitted work"
    assert not list(home.glob("claude-skills.retired-*"))
    log = (home / ".local/state/claude-skills/refresh.log").read_text().splitlines()
    assert len(log) == 1 and "installed=" not in log[0]


@pytest.mark.parametrize("value", ["", "~/.codex", "relative"])
def test_install_validates_codex_home(inst, monkeypatch, tmp_path, capsys, value):
    installer, home = inst
    monkeypatch.chdir(tmp_path)
    set_profile(monkeypatch, home)
    monkeypatch.setenv("CODEX_HOME", value)
    code = installer.main(["--apply", "--quiet"])
    if value == "relative":
        assert code == 1 and "CODEX_HOME must be an absolute path" in capsys.readouterr().out
        assert not (home / ".codex").exists()
    else:
        assert code == 0
        assert (home / ".codex/config.toml").is_file()
        assert (home / ".codex/AGENTS.md").is_file()
    assert not (tmp_path / "AGENTS.md").exists()
    assert not (tmp_path / "config.toml").exists()
    assert not (tmp_path / "relative").exists()


@pytest.mark.parametrize("flag", ["--aply", "--app"])
def test_install_rejects_unknown_flags(inst, flag):
    installer, home = inst
    with pytest.raises(SystemExit) as error:
        installer.main([flag])
    assert error.value.code == 2 and not list(home.iterdir())


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_install_skips_nonregular_rule_and_shell_targets(inst, monkeypatch, capsys):
    installer, home = inst
    target = home / ".claude/CLAUDE.md"
    target.mkdir(parents=True)
    profile = home / ".profile"
    os.mkfifo(profile)
    rc = home / ".bashrc"
    rc.symlink_to(rc)
    monkeypatch.setattr(installer, "SHELL_FILES", [profile, rc])
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert installer.main(["--apply"]) == 3
    output = capsys.readouterr().out
    for invalid in (target, profile, rc):
        assert str(invalid) in output
    assert target.is_dir() and rc.is_symlink()


def test_quiet_install_suppresses_statusline_notes(inst, capsys):
    installer, home = inst
    path = home / ".claude/settings.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"statusLine": {"type": "command", "command": "custom-statusline"}}))
    assert installer.main(["--apply", "--quiet"]) == 0
    assert capsys.readouterr() == ("", "")
    assert json.loads(path.read_text())["statusLine"]["command"] == "custom-statusline"


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_failed_xreview_link_replace_leaves_the_existing_link(inst, monkeypatch):
    installer, home = inst
    link = home / ".local/bin/xreview"
    previous = str(home / "claude-skills/bin/xreview")
    link.parent.mkdir(parents=True)
    link.symlink_to(previous)
    replace = os.replace

    def fail_link_replace(src, dest):
        if dest == link:
            assert Path(src).is_symlink() and os.readlink(link) == previous
            raise OSError("replacement failed")
        return replace(src, dest)

    monkeypatch.setattr(installer.os, "replace", fail_link_replace)
    assert installer.main(["--apply", "--quiet"]) == 3
    assert list(link.parent.iterdir()) == [link] and os.readlink(link) == previous


def test_inventory_validates_arguments_and_handles_missing_repository(monkeypatch, capsys):
    inv = load_inventory()
    calls = []

    def fake_run(*cmd, cwd=None):
        calls.append(cmd)
        return "main" if cmd[:3] == ("gh", "repo", "view") else '{"data":{"repository":null}}'

    monkeypatch.setattr(inv, "run", fake_run)
    for args in (["--stale-days", "-1", "owner/repo"], ["owner/.."], ["owner/repo/extra"]):
        with pytest.raises(SystemExit) as error:
            inv.main(args)
        assert error.value.code == 2
    assert calls == []
    inv.main(["owner/repo", "--stale-days", "3"])
    output = json.loads(capsys.readouterr().out)
    assert output["stale_days"] == 3
    assert output["repos"]["owner/repo"]["error"] == "graphql query returned no repository data"
    assert calls[0][-2:] == ("--", "owner/repo")


def test_inventory_marks_local_branches_stale_at_configured_age(tmp_path, monkeypatch):
    inv = load_inventory()
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
        "commit", "--allow-empty", "-qm", "base")
    monkeypatch.setattr(inv, "days_since", lambda date: 3 if date else None)
    assert inv.local(tmp_path, "main", stale_days=3)["branches"][0]["stale"] is True
    assert inv.local(tmp_path, "main", stale_days=4)["branches"][0]["stale"] is False


@pytest.mark.parametrize("env_var", ["CLAUDE_CONFIG_DIR", "GROK_HOME"])
def test_install_rejects_relative_claude_and_grok_paths(inst, monkeypatch, tmp_path, capsys, env_var):
    installer, home = inst
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(env_var, "relative")
    assert installer.main(["--apply"]) == 1
    assert f"{env_var} must be an absolute path" in capsys.readouterr().out
    assert not (tmp_path / "relative").exists()
    assert not list(home.iterdir())


def test_install_still_installs_core_when_optional_statusline_cannot_load(inst, monkeypatch, capsys):
    installer, home = inst

    def missing():
        raise FileNotFoundError("missing optional status line files")

    monkeypatch.setattr(installer, "statusline_installer", missing)
    assert installer.main(["--apply"]) == 3
    assert "status line installer couldn't load" in capsys.readouterr().out
    assert (home / ".codex/AGENTS.md").is_file()
    if sys.platform == "win32":
        assert (home / ".local/bin/xreview.exe").is_file()
    else:
        assert (home / ".local/bin/xreview").is_symlink()



@pytest.mark.skipif(sys.platform != "win32", reason="Windows launcher migration")
def test_windows_launcher_replaces_only_the_managed_batch_file(inst):
    installer, home = inst
    directory = home / ".local/bin"
    directory.mkdir(parents=True)
    legacy = directory / "xreview.cmd"
    launcher = directory / "xreview.exe"
    legacy.write_bytes(b"my launcher\r\n")
    assert installer.main(["--apply"]) == 3
    assert legacy.read_bytes() == b"my launcher\r\n" and not launcher.exists()
    legacy.write_bytes(installer.platform.LEGACY_LAUNCHER_MARKER + b"\r\n")
    assert installer.main(["--apply"]) == 0
    assert not legacy.exists()
    native = launcher.read_bytes()
    assert installer.platform.is_xreview_launcher(native)
    assert installer.main(["--apply"]) == 0
    assert launcher.read_bytes() == native

@pytest.mark.skipif(sys.platform != "win32", reason="checks a junctioned ~/.agents on Windows")
def test_windows_junctioned_agents_is_refused_and_install_continues(inst, capsys, tmp_path):
    from windows_test_support import create_junction
    installer, home = inst
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "skills").mkdir(parents=True)
    create_junction(home / ".agents", elsewhere)
    assert installer.main(["--apply"]) == 3
    assert "could not check the Codex skill links" in capsys.readouterr().out
    assert list((elsewhere / "skills").iterdir()) == []
    assert (home / ".codex/AGENTS.md").is_file()


def test_install_skips_invalid_utf8_codex_config(inst, capsys):
    installer, home = inst
    config = home / ".codex/config.toml"
    config.parent.mkdir()
    config.write_bytes(b"\xff")
    assert installer.main(["--apply"]) == 3
    assert "couldn't be read" in capsys.readouterr().out
    assert config.read_bytes() == b"\xff"
    assert (home / ".codex/AGENTS.md").is_file()


def test_inventory_marks_idle_failed_and_conflicting_prs_stale(monkeypatch):
    inv = load_inventory()
    prs = []
    for number, (days, draft, check, mergeable) in enumerate([
        ("7.01", False, "SUCCESS", "MERGEABLE"), ("8", True, "SUCCESS", "MERGEABLE"),
        ("0", True, "FAILURE", "MERGEABLE"), ("0", False, "SUCCESS", "CONFLICTING"),
        ("6.99", False, "SUCCESS", "MERGEABLE"),
    ], 1):
        prs.append({"number": number, "title": "test", "isDraft": draft, "headRefName": "branch",
                    "headRefOid": "a" * 40, "author": None, "updatedAt": days, "createdAt": days,
                    "mergeable": mergeable, "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": check}}}]}})
    data = {"data": {"repository": {
        "refs": {"nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}},
        "pullRequests": {"nodes": prs, "pageInfo": {"hasNextPage": False, "endCursor": None}},
    }}}
    monkeypatch.setattr(inv, "days_since", float)
    monkeypatch.setattr(inv, "run", lambda *cmd: "main" if cmd[:3] == ("gh", "repo", "view") else json.dumps(data))
    assert [p["stale"] for p in inv.remote("owner", "repo")["open_prs"]] == [True, False, True, True, False]
    assert [p["stale"] for p in inv.remote("owner", "repo", 4)["open_prs"]] == [True, True, True, True, True]


def test_inventory_ignores_git_overrides_and_disables_index_writes(tmp_path, monkeypatch):
    inv = load_inventory()
    other = tmp_path / "other"
    for path in (tmp_path, other):
        path.mkdir(exist_ok=True)
        git(path, "init", "-q", "-b", "main")
        git(path, "remote", "add", "origin", "https://github.com/owner/repo")
    # Keep the second repository out of the parent checkout's status.
    (tmp_path / ".git/info/exclude").write_text("/other/\n")
    (tmp_path / "dirty.txt").write_text("dirty")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    run = subprocess.run

    def check_git_env(cmd, **kwargs):
        env = kwargs["env"]
        assert "GIT_DIR" not in env and "GIT_WORK_TREE" not in env
        assert env["GIT_OPTIONAL_LOCKS"] == "0"
        return run(cmd, **kwargs)

    monkeypatch.setattr(inv.subprocess, "run", check_git_env)
    result = inv.local(tmp_path, "main", "owner/repo")
    assert result["dirty_files"] == 1
    assert Path(result["worktrees"][0]["path"]) == tmp_path.resolve()
