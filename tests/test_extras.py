"""extras/: optional host hooks, never installed by bin/install and never part of the plugin."""
import io
from http.client import IncompleteRead
import json
import os
import re
import runpy
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from windows_test_support import set_profile

ROOT = Path(__file__).resolve().parents[1]
EXTRAS = ROOT / "extras"


def fragments():
    return sorted(EXTRAS.glob("*/claude-settings.fragment.json"))


def test_each_fragment_runs_scripts_that_exist_in_the_install_clone():
    assert len(fragments()) == 1
    for fragment in fragments():
        data = json.loads(fragment.read_text())
        commands = [h["command"] for groups in data["hooks"].values() for g in groups for h in g["hooks"]]
        assert commands
        for command in commands:
            path = re.search(r'"\$HOME/\.claude-skills/([^"]+)"', command).group(1)
            assert (ROOT / path).is_file(), (fragment, command)
            assert os.access(ROOT / path, os.X_OK)


def test_the_scripts_compile_on_this_python():
    for script in EXTRAS.glob("*/*.py"):
        subprocess.run([sys.executable, "-m", "py_compile", str(script)], check=True)


def test_extras_stay_outside_the_plugin_and_the_installer():
    assert not list((ROOT / "plugins").rglob("local_notification.py"))
    for tool in ("refresh", "setup"):
        assert "extras" not in (ROOT / "bin" / tool).read_text()
    # The installer sets up the status line, and no other extra.
    install = (ROOT / "bin/install").read_text()
    assert install.count("extras") == install.count("extras/tui-statusline") > 0


@pytest.mark.skipif(sys.platform == "darwin", reason="on macOS they really notify and keep the Mac awake")
def test_the_macos_hooks_do_nothing_elsewhere():
    for script in ("local_notification.py", "keep_awake.py"):
        run = subprocess.run([sys.executable, str(EXTRAS / "macos-hooks" / script)], input='{"hook_event_name": "Stop"}',
                             capture_output=True, text=True, timeout=30)
        assert run.returncode == 0 and run.stdout == "" and run.stderr == ""


def load(path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("table, expected", [
    ({100: (99, "/bin/sh"), 99: (1, "/Users/me/.local/share/claude/versions/2.1.166")}, 99),  # native installer
    ({100: (99, "/bin/zsh"), 99: (50, "node"), 50: (1, "-zsh")}, 99),  # npm install, from a login shell
    ({100: (1, "/opt/homebrew/bin/claude")}, 100),  # the hook run without a shell
])
def test_keep_awake_follows_the_claude_code_process_however_it_was_installed(monkeypatch, table, expected):
    keep_awake = load(EXTRAS / "macos-hooks/keep_awake.py")
    monkeypatch.setattr(keep_awake.os, "getppid", lambda: 100)
    monkeypatch.setattr(keep_awake, "process_info", lambda pid: table[pid])
    assert keep_awake.claude_process_id() == expected


@pytest.mark.skipif(sys.platform == "win32", reason="exercises the macOS keep-awake hook")
def test_keep_awake_on_macos_waits_on_that_process(monkeypatch, tmp_path):
    keep_awake = load(EXTRAS / "macos-hooks/keep_awake.py")
    started = []
    (tmp_path / "caffeinate").write_text("")
    monkeypatch.setattr(keep_awake.sys, "platform", "darwin")
    monkeypatch.setattr(keep_awake, "CAFFEINATE", str(tmp_path / "caffeinate"))
    monkeypatch.setattr(keep_awake, "claude_process_id", lambda: 4321)
    monkeypatch.setattr(keep_awake.subprocess, "run",
                        lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, "", ""))
    monkeypatch.setattr(keep_awake.subprocess, "Popen", lambda args, **kw: started.append(args))
    assert keep_awake.main() == 0
    assert started == [[str(tmp_path / "caffeinate"), "-i", "-w", "4321"]]


# ---- extras/tui-statusline -----------------------------------------------------

STATUSLINE = EXTRAS / "tui-statusline/statusline.py"
SL_INSTALL = EXTRAS / "tui-statusline/install.py"
ANSI_RE = re.compile(r"\033\[[0-9;]*m")


def command_uses_vendor(command, vendor):
    if sys.platform == "win32":
        import base64
        executable, payload = command.rsplit(" -NoProfile -EncodedCommand ", 1)
        executable = Path(executable.strip('"'))
        assert executable.is_absolute() and executable.name.lower() == "powershell.exe"
        command = base64.b64decode(payload).decode("utf-16-le")
    return f"--vendor {vendor}" in command


def plain_text(text):
    return ANSI_RE.sub("", text)


def run_statusline(payload, *flags, **env):
    # setup-python's Linux interpreter may need its tool-cache library directory.
    clean_env = {key: os.environ[key] for key in ("PATH", "HOME", "LD_LIBRARY_PATH") if key in os.environ}
    clean_env.update(env)
    if sys.platform == "win32":
        for name in ("SystemRoot", "USERPROFILE", "HOMEDRIVE", "HOMEPATH"):
            clean_env[name] = os.environ[name]
    return subprocess.run(
        [sys.executable, str(STATUSLINE), *flags],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=clean_env,
        timeout=15,
    )


def test_tui_statusline_renders_claude_agy_and_jail_independently(tmp_path):
    claude_cfg = tmp_path / "claude"
    claude_cfg.mkdir()
    (claude_cfg / "settings.json").write_text(json.dumps({"effortLevel": "high"}))

    claude_out = run_statusline(
        {
            "model": {"id": "claude-opus-5-5", "display_name": "Opus 5.5"},
            "context_window": {"context_window_size": 200000, "current_usage": {"input_tokens": 50000}},
            "session_name": "fix sync",
            "session_id": "12345678-aaaa",
            "cwd": "/Users/me/proj",
        },
        "--vendor",
        "claude",
        CLAUDE_CONFIG_DIR=str(claude_cfg),
        COLUMNS="120",
    )
    assert claude_out.returncode == 0
    c_plain = plain_text(claude_out.stdout)
    assert "CLAUDE CODE SESSION" in c_plain
    assert "25% (50k/200k tokens)" in c_plain
    assert "EFFORT: high" in c_plain
    assert "fix sync [12345678]" in c_plain

    # Antigravity reads conversation_title, used_percentage and its own effort without reading ~/.claude/settings.json.
    agy_out = run_statusline(
        {
            "model": {"id": "gemini-4-carbon-medium", "display_name": "Gemini 4 Carbon (Medium)"},
            "context_window": {
                "context_window_size": 1000000,
                "used_percentage": 14.24,
                "current_usage": {"input_tokens": 80000},
            },
            "conversation_title": "agy feature chat",
            "session_id": "abcdef9900",
            "workspace": {"current_dir": "/Users/me/app"},
        },
        "--vendor",
        "agy",
        CLAUDE_CONFIG_DIR=str(claude_cfg),
        CLAUDE_EFFORT="xhigh",
        COLUMNS="120",
    )
    assert agy_out.returncode == 0
    a_plain = plain_text(agy_out.stdout)
    assert "ANTIGRAVITY SESSION" in a_plain
    assert "14.2% (80k/1000k tokens)" in a_plain
    assert "agy feature chat [abcdef99]" in a_plain
    assert "EFFORT: medium" in a_plain and "xhigh" not in a_plain

    # JAIL=1 swaps header to 🔒 JAIL and suppresses duplicate PWD line when inside JAIL_PROJECT.
    jail_out = run_statusline(
        {"model": {"display_name": "Opus 5.5"}, "cwd": "/workspace/repo"},
        "--vendor",
        "claude",
        JAIL="1",
        JAIL_PROJECT="/workspace/repo",
        COLUMNS="120",
    )
    j_plain = plain_text(jail_out.stdout)
    assert "🔒 JAIL:" in j_plain and "PWD:" not in j_plain


def test_tui_statusline_grok_uses_live_tokens_and_stays_within_five_lines_and_1024_chars():
    payload = {
        "schema_version": 1,
        "model": {"id": "grok-4.7", "display_name": "Grok 4.7"},
        "effort": {"level": "xhigh"},
        "context_window": {
            "context_window_size": 256000,
            "context_tokens": 64000,
            "session_input_tokens": 900000,
            "session_usage": {"input_tokens": 900000},
            "auto_compact_threshold_percent": 80,
        },
        "session_name": "grok-tab-" + ("x" * 1200),
        "session_id": "deadbeefcafe",
        "workspace": {"current_dir": "/Users/me/" + ("very-long-dir/" * 80)},
    }
    narrow = run_statusline(payload, "--vendor", "grok", COLUMNS="80")
    assert narrow.returncode == 0
    lines = narrow.stdout.rstrip("\n").splitlines()
    assert len(lines) <= 5
    assert all(len(line) <= 1024 for line in lines)
    joined = plain_text("\n".join(lines))
    assert "GROK BUILD SESSION" in joined
    assert "25% (64k/256k tokens · compact at 204k)" in joined
    assert "900k" not in joined
    assert "EFFORT: xhigh" in joined
    last_plain = plain_text(lines[-1])
    assert "CONVERSATION:" in last_plain and "PWD:" in last_plain


def test_statusline_defaults_to_subscription_and_switches_sources(tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path)}
    payload = {"rate_limits": {
        "five_hour": {"used_percentage": 0}, "seven_day": {"used_percentage": 41.2},
        "spend_limit": {"used_usd": 12, "limit_usd": 20},
    }}
    default = run_statusline(payload, **env, CLAUDE_STATUS_BUDGET_URL="https://[")
    assert "USAGE: 5h 0% used · 7d 41% used" in plain_text(default.stdout)
    assert run_statusline({}, "--usage", "api", **env).returncode == 0
    api = run_statusline(payload, **env)
    assert "USAGE: API gateway · $12.00 / $20.00" in plain_text(api.stdout)
    assert run_statusline({}, "--usage", "subscription", **env).returncode == 0
    assert "5h 0% used" in run_statusline(payload, **env).stdout


def test_statusline_uses_antigravity_quota_and_does_not_infer_grok_quota(tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path)}
    agy = run_statusline({"quota": {"gemini-weekly": {"remaining_fraction": 0.8}}}, "--vendor", "agy", **env)
    assert "USAGE: gemini weekly 20% used" in plain_text(agy.stdout)
    grok = run_statusline({"cost": {"total_cost_usd": 4}}, "--vendor", "grok", **env)
    assert "USAGE: Subscription usage unavailable" in plain_text(grok.stdout)
    assert "$4" not in grok.stdout


@pytest.mark.parametrize("truncated, expected", [
    (None, "Gateway user · $15.00 / $20.00"), ("/user/info", "API key · $0.00"),
    ("/key/info", "Session cost · $1.25 · gateway unavailable"),
])
def test_api_mode_keeps_gateway_user_cap_and_falls_back_to_session_cost(tmp_path, monkeypatch, truncated, expected):
    monkeypatch.setenv("CLAUDE_STATUS_BUDGET_URL", "https://gateway.example.test")
    monkeypatch.setenv("LITELLM_TOKEN", "test-token")
    monkeypatch.setenv("TUI_STATUSLINE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    module = runpy.run_path(str(STATUSLINE))
    module["set_usage_source"]("api")
    calls = []

    class Gateway:
        def open(self, request, timeout):
            calls.append(request.full_url)
            if truncated and truncated in request.full_url:
                raise IncompleteRead(b"{}", 10)
            data = {"info": {"spend": 0, "max_budget": None, "user_id": "test-user"}}
            if "/user/info" in request.full_url:
                data = {"user_info": {"spend": 15, "max_budget": 20}}
            return io.BytesIO(json.dumps(data).encode())

    monkeypatch.setattr(module["urllib"].request, "build_opener", lambda *args: Gateway())
    payload = {"cost": {"total_cost_usd": 1.25}}
    assert module["usage_display"](payload, "claude") == expected
    assert len(calls) == (1 if truncated == "/key/info" else 2)
    monkeypatch.delenv("LITELLM_TOKEN")
    assert module["usage_display"](payload, "claude") == "Session cost · $1.25 · gateway unavailable"


def test_codex_mcp_footer_replies_with_the_selected_source(tmp_path):
    uri = "ui://tui-statusline/codex"
    state = {"account": {"rate_limits": [{"limit_id": "codex", "primary_limit": {"window_minutes": 300, "used_percent": 25}}]},
             "thread": {"model": {"display_name": "Sol", "reasoning_level": "medium"},
                        "workspace": {"cwd": "/tmp/long/path/project"},
                        "usage": {"context": {"used_percentage": 33}, "cost": {"total_cost_usd": 0.42}}}}
    calls = [{"id": 1, "method": "tools/list"}, {"id": 2, "method": "resources/read", "params": {
        "uri": uri, "_meta": {"com.openai/codex-statusline-state": state},
    }}]
    env = {"XDG_CONFIG_HOME": str(tmp_path)}
    for source, usage in (("subscription", "Usage · 5h 25% used"), ("api", "Usage · $0.42 est. session")):
        assert run_statusline({}, "--usage", source, **env).returncode == 0
        result = subprocess.run([sys.executable, str(STATUSLINE.with_name("codex_statusline.py"))],
                                input="".join(json.dumps(call) + "\n" for call in calls),
                                env={**os.environ, **env}, text=True, capture_output=True, check=True, timeout=5)
        tools, read = map(json.loads, result.stdout.splitlines())
        assert tools["result"]["tools"][0]["_meta"]["openai/ui"]["entrypoints"][0]["resourceUri"] == uri
        tree = json.loads(read["result"]["contents"][0]["text"])
        assert tree["props"]["wrap"] == "wrap"
        assert [item["children"][0] for item in tree["children"]] == ["Sol · medium", "Context 33%", usage, "project"]


def test_tui_statusline_installer_wires_all_four_vendors_and_merges_existing_codex_tui_table(tmp_path):
    target = tmp_path / "share/tui-statusline"
    claude_cfg = tmp_path / ".claude/settings.json"
    agy_cfg = tmp_path / ".gemini/antigravity-cli/settings.json"
    grok_cfg = tmp_path / ".grok/config.toml"
    codex_cfg = tmp_path / ".codex/config.toml"

    claude_cfg.parent.mkdir(parents=True)
    claude_cfg.write_text(json.dumps({"theme": "dark"}) + "\n")
    agy_cfg.parent.mkdir(parents=True)
    agy_cfg.write_text(json.dumps({"model": "Gemini 4 Carbon"}) + "\n")
    grok_cfg.parent.mkdir(parents=True)
    grok_cfg.write_text('[marketplace]\nofficial_marketplace_auto_installed = true\n')
    codex_cfg.parent.mkdir(parents=True)
    codex_cfg.write_text(
        'project_doc_max_bytes = 65536\n\n[tui]\nscreen_reader_detection_done = true\nstatus_line = [\n  "model-name",\n]\n\n'
        '# hooks start\n[[hooks.SessionStart]]\nmatcher = ""\n[[hooks.SessionStart.hooks]]\ntype = "command"\ncommand = "echo ok"\n# hooks end\n'
    )

    tomllib = pytest.importorskip("tomllib")
    cmd = [
        sys.executable,
        str(SL_INSTALL),
        "--target",
        str(target),
        "--claude-settings",
        str(claude_cfg),
        "--agy-settings",
        str(agy_cfg),
        "--grok-config",
        str(grok_cfg),
        "--codex-config",
        str(codex_cfg),
        "--vendors",
        "claude,agy,grok,codex",
        "--force",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stdout + res.stderr
    assert (target / "statusline.py").is_file() and os.access(target / "terminal-statusline.sh", os.X_OK)

    c_data = json.loads(claude_cfg.read_text())
    assert c_data["theme"] == "dark" and command_uses_vendor(c_data["statusLine"]["command"], "claude")
    a_data = json.loads(agy_cfg.read_text())
    assert a_data["statusLine"]["enabled"] is True and a_data["statusLine"]["stack_with_default"] is False
    assert command_uses_vendor(a_data["statusLine"]["command"], "agy")

    g_data = tomllib.loads(grok_cfg.read_text())
    assert g_data["marketplace"]["official_marketplace_auto_installed"] is True
    assert g_data["ui"]["status_line"]["type"] == "command"
    assert command_uses_vendor(g_data["ui"]["status_line"]["command"], "grok")

    codex_text = codex_cfg.read_text()
    assert codex_text.count("[tui]") == 1 and "model-name" not in codex_text
    x_data = tomllib.loads(codex_text)
    assert x_data["tui"]["screen_reader_detection_done"] is True
    assert x_data["tui"]["status_line"][0] == "model-with-reasoning"
    assert x_data["tui"]["status_line_use_colors"] is True
    assert x_data["hooks"]["SessionStart"][0]["hooks"][0]["command"] == "echo ok"

    # Refuses replacing an unrelated script even if also named terminal-statusline.sh unless --force is given.
    no_force_cmd = [x for x in cmd if x != "--force"]
    claude_cfg.write_text(json.dumps({"statusLine": {"type": "command", "command": "sh /opt/other/terminal-statusline.sh"}}) + "\n")
    refused = subprocess.run(no_force_cmd, capture_output=True, text=True, timeout=30)
    assert refused.returncode != 0 and "/opt/other/terminal-statusline.sh" in refused.stderr + refused.stdout
    forced = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    assert forced.returncode == 0


@pytest.mark.parametrize("initial", [
    "[tui]",
    '["tui"]\n"status_line" = ["model-name"]\n',
    "[tui]\n'status_line' = [\n  'model-name',\n]\n",
])
def test_statusline_installs_into_valid_toml_forms(tmp_path, initial):
    tomllib = pytest.importorskip("tomllib")
    path = tmp_path / "codex.toml"
    path.write_text(initial)
    result = subprocess.run([sys.executable, str(SL_INSTALL), "--target", str(tmp_path / "bundle"),
                             "--vendors", "codex", "--codex-config", str(path), "--force"],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert tomllib.loads(path.read_text())["tui"]["status_line"][0] == "model-with-reasoning"


def test_statusline_preserves_toml_sibling_after_command_with_brackets(tmp_path):
    tomllib = pytest.importorskip("tomllib")
    path = tmp_path / "grok.toml"
    path.write_text('[ui . "status_line"]\ntype = "command"\ncommand = "echo [#1]"\nrefresh_interval = 30\n')
    result = subprocess.run([sys.executable, str(SL_INSTALL), "--target", str(tmp_path / "bundle"),
                             "--vendors", "grok", "--grok-config", str(path), "--force"],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    status_line = tomllib.loads(path.read_text())["ui"]["status_line"]
    assert status_line["refresh_interval"] == 30 and command_uses_vendor(status_line["command"], "grok")


def test_statusline_bad_config_leaves_all_selected_vendors_alone(tmp_path):
    claude, codex, target = (tmp_path / name for name in ("claude.json", "codex.toml", "bundle"))
    claude.write_text('{"theme": "dark"}')
    codex.write_text("[broken")
    result = subprocess.run([sys.executable, str(SL_INSTALL), "--target", str(target), "--vendors", "claude,codex",
                             "--claude-settings", str(claude), "--codex-config", str(codex)],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode != 0 and "Traceback" not in result.stderr
    assert "invalid TOML" in result.stderr or "not valid TOML" in result.stderr or "3.11+" in result.stderr
    assert claude.read_text() == '{"theme": "dark"}' and not target.exists()


def test_claude_context_uses_live_limit_and_percent(tmp_path):
    import shutil
    status = tmp_path / "statusline.py"
    shutil.copyfile(STATUSLINE, status)
    (tmp_path / "model-catalog.json").write_text(json.dumps({"models": [{"id": "example", "inputLimit": 200000}]}))
    context = {"context_window_size": 1000000, "used_percentage": 10}
    for usage, expected in (({"input_tokens": 100000}, "10% (100k/1000k tokens)"),
                            (None, "10% (limit 1000k)")):
        payload = {"model": {"id": "example[1m]"}, "context_window": {**context, "current_usage": usage}}
        result = subprocess.run([sys.executable, str(status), "--vendor", "claude"], input=json.dumps(payload),
                                capture_output=True, text=True, timeout=15)
        assert result.returncode == 0 and expected in plain_text(result.stdout)


def test_statusline_rejects_config_path_that_overlaps_bundle(tmp_path):
    config = tmp_path / "statusline.py"
    config.write_text('{"theme": "dark"}')
    result = subprocess.run([sys.executable, str(SL_INSTALL), "--target", str(tmp_path), "--vendors", "claude",
                             "--claude-settings", str(config)], capture_output=True, text=True, timeout=15)
    assert result.returncode != 0 and "overlaps the status-line bundle" in result.stderr
    assert config.read_text() == '{"theme": "dark"}'


def test_statusline_handles_empty_claude_config_and_hardlinked_bundle(tmp_path, monkeypatch):
    set_profile(monkeypatch, tmp_path)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "")
    target = tmp_path / "bundle"
    target.mkdir()
    config = tmp_path / ".claude/settings.json"
    config.parent.mkdir()
    config.write_text('{"theme": "dark"}')
    os.link(config, target / "statusline.py")
    result = subprocess.run([sys.executable, str(SL_INSTALL), "--target", str(target), "--vendors", "claude"],
                            cwd=tmp_path, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    data = json.loads(config.read_text())
    assert data["theme"] == "dark" and command_uses_vendor(data["statusLine"]["command"], "claude")
    assert (target / "statusline.py").read_text() == STATUSLINE.read_text()
    assert not (tmp_path / "settings.json").exists()


HELPERS = EXTRAS / "desktop-agent-helpers"


def test_desktop_helper_examples_parse_and_keep_the_ask_first_shell_rule():
    json.loads((HELPERS / "toad.example.json").read_text())
    text = re.sub(r"^\s*//.*$", "", (HELPERS / "opencode/opencode.example.jsonc").read_text(), flags=re.M)
    rules = json.loads(text)["permissions"]
    shell = [r for r in rules if r["action"] == "shell"]
    assert shell[0] == {"action": "shell", "resource": "*", "effect": "ask"}
    # Commands that run repository code must not be pre-approved in the global example.
    assert [r["resource"] for r in shell if r["effect"] == "allow"] == [
        "git status", "git status --short", "git diff", "git diff --staged"]


ZSH = shutil.which("zsh")


@pytest.mark.skipif(sys.platform == "win32", reason="exercises a POSIX shell script")
@pytest.mark.skipif(ZSH is None, reason="needs zsh")
def test_desktop_launchers_forward_arguments_and_keep_refresh_output_off_stdout(tmp_path):
    bin_dir, home = tmp_path / "bin", tmp_path / "home"
    (home / ".claude-skills/bin").mkdir(parents=True)
    bin_dir.mkdir()
    for name in ("toad", "opencode"):
        (bin_dir / name).write_text(f'#!/bin/sh\nprintf "{name}"; for a in "$@"; do printf " [%s]" "$a"; done; echo\n')
        (bin_dir / name).chmod(0o755)
    refresh = home / ".claude-skills/bin/refresh"
    refresh.write_text("#!/bin/sh\necho REFRESH\nexit 3\n")
    refresh.chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(home)}

    def zsh(script):
        full = f"alias opencode='echo ALIAS'; source {shlex.quote(str(HELPERS / 'launchers.zsh'))}; setopt errexit; {script}"
        # ZSH is absolute: PATH below no longer includes a Homebrew or Nix zsh.
        return subprocess.run([ZSH, "-f", "-i", "-c", full], capture_output=True, text=True, env=env, cwd=tmp_path)

    assert zsh("eval 'toad-codex \"my proj\" extra --serve'").stdout == "toad [acp] [codex-acp] [-t] [Codex] [my proj] [extra] [--serve]\n"
    assert zsh("eval 'toad-agy --serve'").stdout == "toad [acp] [agy acp] [-t] [Antigravity] [.] [--serve]\n"
    session = zsh("eval 'opencode run hi'")
    assert session.stdout == "opencode [run] [hi]\n" and "REFRESH" in session.stderr
    for quiet in ("opencode --help", "opencode run --help", "opencode session list", "opencode auth login"):
        result = zsh(f"eval '{quiet}'")
        assert result.stdout.startswith("opencode [") and "REFRESH" not in result.stderr, quiet



def test_statusline_reads_claude_settings_once_per_render(tmp_path, monkeypatch):
    cfg = tmp_path / "settings.json"
    cfg.write_text('{"effortLevel":"high"}')
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    module = runpy.run_path(str(STATUSLINE))
    reads = []
    read = Path.read_text

    def track(path, *args, **kwargs):
        if path == cfg:
            reads.append(path)
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", track)
    data = {"context_window": {"context_window_size": 1000, "current_usage": {"input_tokens": 10}}}
    assert "EFFORT: high" in plain_text(module["render"](data, "usage", 120))
    cfg.write_text('{"effortLevel":"low"}')
    assert "EFFORT: low" in plain_text(module["render"](data, "usage", 120))
    module["render"](data, "usage", 120, "agy")
    assert reads == [cfg, cfg]


@pytest.mark.parametrize("vendor", ["claude", "grok", "agy"])
def test_statusline_ignores_nonfinite_context_values(vendor):
    mod = runpy.run_path(str(STATUSLINE))
    window = {"context_window_size": float("inf"), "used_percentage": float("inf"),
              "context_tokens": float("inf"), "current_usage": {"input_tokens": float("inf")}}
    rendered = plain_text(mod["render"]({"context_window": window}, "usage", 120, vendor))
    assert "awaiting usage" in rendered and "inf%" not in rendered


def test_statusline_budget_publishes_a_complete_cache_file(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_STATUS_BUDGET_URL", "https://gateway.example.test")
    monkeypatch.setenv("LITELLM_TOKEN", "test-token")
    monkeypatch.setenv("TUI_STATUSLINE_CACHE_DIR", str(tmp_path))
    mod = runpy.run_path(str(STATUSLINE))
    replace = os.replace
    writes = []

    class Gateway:
        def open(self, request, timeout):
            return io.BytesIO(b'{"info":{"spend":1,"max_budget":20}}')

    def check_replace(src, dest):
        assert Path(src).parent == dest.parent == tmp_path
        assert not dest.exists()
        writes.append(json.loads(Path(src).read_text()))
        replace(src, dest)

    monkeypatch.setattr(mod["urllib"].request, "build_opener", lambda *args: Gateway())
    monkeypatch.setattr(os, "replace", check_replace)
    assert mod["budget"]() == mod["budget"]() == writes[0]
    assert len(writes) == len(list(tmp_path.iterdir())) == 1


def test_toml_fallback_spawns_once_to_strip_multiline_values(monkeypatch):
    pytest.importorskip("tomllib")
    installer = load(SL_INSTALL)
    monkeypatch.setitem(sys.modules, "tomllib", None)
    if installer.WINDOWS:
        monkeypatch.setattr(installer.platform, "executable_words", lambda words: [sys.executable])
    else:
        monkeypatch.setattr(installer.shutil, "which", lambda name: sys.executable)
    run = subprocess.run
    calls = []

    def spy(*args, **kwargs):
        calls.append(args[0])
        return run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    array = ['status_line = [\n', *['  "model",\n'] * 20, ']\n']
    assert installer.strip_toml_keys([*array, "other = 1\n"], {"status_line"}) == ["other = 1\n"]
    assert len(calls) == 1


@pytest.mark.parametrize("payload", ["null", "[]", "1", '{"hook_event_name":[]}'])
def test_local_notification_ignores_nonobject_or_invalid_event(payload, monkeypatch):
    mod = load(EXTRAS / "macos-hooks/local_notification.py")
    monkeypatch.setattr(mod.sys, "platform", "darwin")
    monkeypatch.setattr(mod.sys, "stdin", io.StringIO(payload))
    monkeypatch.setattr(mod.subprocess, "run", lambda *args, **kwargs: pytest.fail("unexpected notification"))
    mod.main()


@pytest.mark.skipif(sys.platform == "win32", reason="exercises the macOS keep-awake hook")
def test_keep_awake_reuses_existing_assertion_for_same_parent(monkeypatch, tmp_path):
    keep_awake = load(EXTRAS / "macos-hooks/keep_awake.py")
    executable = tmp_path / "caffeinate"
    executable.touch()
    monkeypatch.setattr(keep_awake.sys, "platform", "darwin")
    monkeypatch.setattr(keep_awake, "CAFFEINATE", str(executable))
    monkeypatch.setattr(keep_awake, "claude_process_id", lambda: 4321)
    started = [[str(executable), "-i", "-w", "9876"]]

    def ps(*args, **kwargs):
        return subprocess.CompletedProcess(args, 0, "\n".join(" ".join(cmd) for cmd in started), "")

    monkeypatch.setattr(keep_awake.subprocess, "run", ps)
    monkeypatch.setattr(keep_awake.subprocess, "Popen", lambda command, **kwargs: started.append(command))
    assert keep_awake.main() == keep_awake.main() == 0
    assert started == [[str(executable), "-i", "-w", pid] for pid in ("9876", "4321")]


def test_opencode_denies_force_push_variants_root_removal_and_credential_reads():
    from fnmatch import fnmatchcase

    text = re.sub(r"^\s*//.*$", "", (HELPERS / "opencode/opencode.example.jsonc").read_text(), flags=re.M)
    rules = json.loads(text)["permissions"]
    for action, resource in [
        ("shell", "git push -fu origin main"), ("shell", "git push -uf"),
        ("shell", "rm -r -f /"), ("read", ".aws/credentials"), ("read", "/home/user/.netrc"),
        ("read", ".npmrc"), ("read", "~/.config/gh/hosts.yml"),
    ]:
        effects = [r["effect"] for r in rules if r["action"] == action and fnmatchcase(resource, r["resource"])]
        assert effects[-1] == "deny"
