"""xreview and bin/install, exercised against fake claude/codex executables."""
import threading
import hashlib, importlib.machinery, importlib.util, json, os, re, shlex, signal, subprocess, sys, time
from pathlib import Path
from types import SimpleNamespace
import pytest
from windows_test_support import isolated_path, set_profile, write_executable

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def make_private_directory(directory):
    if sys.platform == "win32":
        load("xr_acl", ROOT / "bin/xreview").platform.private_mkdir(directory)
    else:
        directory.mkdir(mode=0o700)


def assert_private_directory(directory):
    if sys.platform == "win32":
        platform = load("xr_acl", ROOT / "bin/xreview").platform
        with platform.open_directory(directory, private=True):
            pass
    else:
        assert directory.is_dir() and directory.stat().st_mode & 0o777 == 0o700


def assert_private_file(path):
    if sys.platform == "win32":
        load("xr_acl", ROOT / "bin/xreview").platform.private_read(path)
    else:
        assert path.stat().st_mode & 0o077 == 0


def assert_snapshot_readonly(path):
    if sys.platform != "win32":
        assert path.stat().st_mode & 0o222 == 0
        return
    target = path / "write-probe" if path.is_dir() else path
    with pytest.raises(PermissionError), target.open("ab"):
        pass


def write_credential(path, content):
    if sys.platform == "win32":
        platform = load("xr_acl", ROOT / "bin/xreview").platform
        platform.private_mkdir(path.parent)
        platform.private_write(path, content)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        path.chmod(0o600)


GOOD = "## Important\\nNone.\\n## Suggestions\\nNone.\\n## Nits\\nNone."
FAKE = r'''#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
args = sys.argv[1:]
tool_name = "%(tool)s"
no_stdin_cmds = (["auth"], ["login"], ["models"])
stdin_text = "" if args[:1] in no_stdin_cmds or os.environ.get("FAKE_NO_STDIN") else sys.stdin.read()
prompt_file_text = ""
if "--prompt-file" in args:
    pf = Path(args[args.index("--prompt-file") + 1])
    prompt_file_text = pf.read_text()
log = Path(os.environ["FAKE_LOG"])
tracked_env = (
    "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_CUSTOM_HEADERS", "CLAUDE_CONFIG_DIR",
    "OPENAI_API_KEY", "GEMINI_API_KEY", "CLAUDE_CODE_PLUGIN_DIRS",
    "GOOGLE_API_KEY", "XAI_API_KEY", "CLAUDECODE", "XREVIEW_CHILD",
)
if os.environ.get("FAKE_EXPECT_BASE_URL") and os.environ.get("ANTHROPIC_BASE_URL") != os.environ["FAKE_EXPECT_BASE_URL"]:
    sys.stderr.write(f"unexpected ANTHROPIC_BASE_URL: {os.environ.get('ANTHROPIC_BASE_URL')!r}\n")
    sys.exit(1)
if os.environ.get("FAKE_EXPECT_AUTH_TOKEN") and os.environ.get("ANTHROPIC_AUTH_TOKEN") != os.environ["FAKE_EXPECT_AUTH_TOKEN"]:
    sys.stderr.write("unexpected ANTHROPIC_AUTH_TOKEN\n")
    sys.exit(1)
cwd_files = sorted(p.relative_to(Path.cwd()).as_posix() for p in Path.cwd().rglob("*") if p.exists())[:40]
if sys.platform == "win32":
    probe = Path.cwd() / "can-write.txt"
    try:
        probe.write_bytes(b"")
    except PermissionError:
        cwd_writable = False
    else:
        probe.unlink()
        cwd_writable = True
else:
    cwd_writable = os.access(Path.cwd(), os.W_OK)
record = json.dumps({
        "tool": tool_name,
        "pid": os.getpid(),
        "args": args,
        "env": sorted(k for k in os.environ if k in tracked_env),
        "stdin": stdin_text,
        "prompt_file": prompt_file_text,
        "cwd_files": cwd_files,
        "cwd_writable": cwd_writable,
    }) + "\n"
if sys.platform == "win32":
    import msvcrt
    with log.with_suffix(".lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        try:
            with log.open("ab") as lf:
                lf.write(record.encode("utf-8"))
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
else:
    with log.open("a", encoding="utf-8") as lf:
        lf.write(record)
if args[:1] in no_stdin_cmds:
    time.sleep(float(os.environ.get("FAKE_AUTH_SLEEP", "0")))
if args[:2] == ["auth", "status"]:
    print(os.environ.get("FAKE_CLAUDE_AUTH", '{"loggedIn": true, "authMethod": "claude.ai", "apiProvider": "firstParty"}'))
elif args == ["--version"]:
    print(os.environ.get("FAKE_CODEX_VERSION", "codex-cli 0.172.0"))
elif args[:2] == ["login", "status"]:
    print(os.environ.get("FAKE_CODEX_AUTH", "Logged in using ChatGPT"))
elif args == ["models"] and tool_name == "agy":
    print(os.environ.get("FAKE_AGY_AUTH", "gemini-4-hydrogen-high\tGemini 4 Hydrogen (High)"))
elif os.environ.get("FAKE_NO_STDIN"):
    sys.stderr.write("fatal: proxy connection refused\n")
    sys.exit(1)
else:
    import subprocess
    if os.environ.get("FAKE_CHILD"):
        subprocess.Popen(["sleep", "30"])
    if os.environ.get("FAKE_DETACHED_CHILD"):
        child = subprocess.Popen(["sleep", "30"], start_new_session=True)
        Path(os.environ["FAKE_DETACHED_CHILD"]).write_text(str(child.pid))
    waiter, _, target = os.environ.get("FAKE_WAIT_FOR", "").partition(":")
    if tool_name == waiter:
        deadline = time.monotonic() + float(os.environ.get("FAKE_WAIT_FOR_SECONDS", "5"))
        while f'"tool": "{target}"' not in log.read_text():
            if time.monotonic() >= deadline:
                sys.exit(f"{target} did not start while the other reviewer was running")
            time.sleep(0.05)
    vendor_upper = tool_name.upper()
    time.sleep(float(os.environ.get(f"FAKE_SLEEP_{vendor_upper}", os.environ.get("FAKE_SLEEP", "0"))))
    fail_this = os.environ.get(f"FAKE_EXIT_{vendor_upper}")
    code = int(fail_this if fail_this is not None else os.environ.get("FAKE_EXIT", "0"))
    raw_out = os.environ.get(f"FAKE_REVIEW_{vendor_upper}") or os.environ.get("FAKE_REVIEW", "%(good)s")
    out = raw_out.replace("\\n", "\n")
    diag_extra = os.environ.get(f"FAKE_DIAG_{vendor_upper}", "")
    no_terminal = os.environ.get("FAKE_NO_TERMINAL") == tool_name
    if "-o" in args:
        print("user\n" + stdin_text + ("" if stdin_text.endswith("\n") else "\n") + "codex\nexec\nrg -n something bin/xreview", flush=True)
        Path(args[args.index("-o") + 1]).write_text(out)
        if os.environ.get("FAKE_CODEX_OUT"):
            print(os.environ["FAKE_CODEX_OUT"], flush=True)
        if diag_extra:
            print(diag_extra, flush=True)
    elif tool_name == "agy":
        print(json.dumps({"event": "init", "init": {"model": args[args.index("--model") + 1]}}), flush=True)
        for _ in range(int(os.environ.get("FAKE_THOUGHTS", "0"))):
            print(json.dumps({"event": "step_update", "step_update": {"step_type": "thought"}}), flush=True)
        print(json.dumps({"event": "step_update", "step_update": {"step_type": "tool", "tool_name": "read_file", "tool_info": {"parameters": {"Path": "bin/xreview"}}}}), flush=True)
        if not no_terminal:
            print(json.dumps({"event": "result", "result": {"status": "SUCCESS" if code == 0 else "ERROR", "response": out if code == 0 else diag_extra or out}}), flush=True)
    elif "stream-json" in args:
        ev = lambda **e: print(json.dumps(e), flush=True)
        ev(type="system", subtype="init", model="fake")
        ev(type="assistant", message={"content": [{"type": "tool_use", "name": "Read", "input": {"file_path": "bin/xreview"}}]})
        if not no_terminal:
            ev(type="result", subtype="success" if code == 0 else "error_during_execution", is_error=code != 0, result=diag_extra or out)
    else:
        print(out)
    time.sleep(float(os.environ.get("FAKE_LINGER", "0")))
    sys.exit(int(os.environ.get("FAKE_FINAL_EXIT", code)))
'''


def _clean_caller_env(monkeypatch):
    for k in (
        "CLAUDECODE", "XREVIEW_MODEL", "XREVIEW_EFFORT", "XREVIEW_AUTHOR_FAMILY",
        "XREVIEW_CHILD", "XREVIEW_BACKEND", "XREVIEW_EXCLUDE_VENDORS", "ANTIGRAVITY_CSRF_TOKEN",
        "ANTIGRAVITY_LS_ADDRESS", "GEMINI_CLI", "CODEX_SANDBOX", "CODEX_THREAD_ID",
        "CODEX_CI", "CODEX_MANAGED_BY_NPM", "GROK_SESSION_ID", "GROK_PROJECT_ROOT", "T3CODE_THREAD_ID",
    ):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def env(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for tool in ("claude", "codex"):
        write_executable(bindir / tool, FAKE % {"tool": tool, "good": GOOD})
    # Symlink git onto isolated PATH so 1-reviewer mode does not pick up host ~/.local/bin/agy.
    import shutil as _shutil
    for sys_tool in ("git", "sh", "sleep", "pgrep", "ps"):
        real = _shutil.which(sys_tool)
        if sys.platform != "win32" and real and not (bindir / sys_tool).exists():
            (bindir / sys_tool).symlink_to(real)
    log = tmp_path / "calls.jsonl"
    log.write_text("", encoding="utf-8")
    monkeypatch.setenv("PATH", isolated_path(bindir))
    monkeypatch.setenv("FAKE_LOG", str(log))
    _clean_caller_env(monkeypatch)
    return tmp_path


@pytest.fixture
def env_all(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for tool in ("claude", "codex", "agy"):
        write_executable(bindir / tool, FAKE % {"tool": tool, "good": GOOD})
    import shutil as _shutil
    for sys_tool in ("git", "sh", "sleep", "pgrep", "ps"):
        real = _shutil.which(sys_tool)
        if sys.platform != "win32" and real and not (bindir / sys_tool).exists():
            (bindir / sys_tool).symlink_to(real)
    log = tmp_path / "calls.jsonl"
    log.write_text("", encoding="utf-8")
    monkeypatch.setenv("PATH", isolated_path(bindir))
    monkeypatch.setenv("FAKE_LOG", str(log))
    _clean_caller_env(monkeypatch)
    return tmp_path


def calls(tmp_path):
    return [json.loads(l) for l in (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()]


def load_xreview_with_fake_env(monkeypatch):
    module = load("xreview", ROOT / "bin/xreview")
    restricted = module.child_env_for
    monkeypatch.setattr(module, "child_env_for", lambda reviewer: {
        **restricted(reviewer),
        **{key: value for key, value in os.environ.items() if key.startswith("FAKE_")},
    })
    return module


def xreview_argv(*args):
    # The fake executables need test controls that the real reviewer environment rejects.
    launcher = """
import os, runpy, sys
sys.argv = sys.argv[1:]
main = runpy.run_path(sys.argv[0])["main"]
child_env_for = main.__globals__["child_env_for"]
main.__globals__["child_env_for"] = lambda reviewer: {
    **child_env_for(reviewer),
    **{k: v for k, v in os.environ.items() if k.startswith("FAKE_")},
}
sys.exit(main())
"""
    utf8 = ["-X", "utf8"] if sys.platform == "win32" else []
    return [sys.executable, *utf8, "-c", launcher, str(ROOT / "bin/xreview"), *args]


def xr(*args, cwd, extra_env=None, process_timeout=20):
    return subprocess.run(xreview_argv(*args), cwd=cwd, capture_output=True,
                          text=True, encoding="utf-8", env={**os.environ, **(extra_env or {})}, timeout=process_timeout)


def saved_receipt(result):
    return Path(result.stderr.split("saved receipt ")[-1].splitlines()[0])


def plan(tmp_path):
    p = tmp_path / "PLAN.md"
    p.write_text("# Plan\nDo the thing.\nexec\ncodex\nSECRET-PROMPT-ECHO finished: completed\n", encoding="utf-8")
    return p


def test_codex_sandbox_stops_before_cli_reviewers_and_keeps_the_pass(env):
    p = plan(env)
    r = xr("plan", str(p), "--author-family", "codex", cwd=env, extra_env={"CODEX_SANDBOX": "seatbelt"})
    assert r.returncode == 2
    assert "outside the sandbox" in r.stderr and "no pass was used" in r.stderr
    assert calls(env) == []
    ok = xr("plan", str(p), "--author-family", "codex", cwd=env)
    assert ok.returncode == 0, ok.stderr
    assert calls(env)


def test_claude_caller_gets_codex_sol_medium_read_only(env):
    r = xr("plan", str(plan(env)), "--brief", "goal", cwd=env, extra_env={"CLAUDECODE": "1", "OPENAI_API_KEY": "x"})
    assert r.returncode == 0, r.stderr
    run = [c for c in calls(env) if c["args"][:1] == ["exec"]][0]
    a = run["args"]
    assert a[a.index("-m") + 1] == "gpt-6.2-sol" and 'model_reasoning_effort="medium"' in a
    assert a[a.index("-s") + 1] == "read-only"
    for flag in ("--ignore-user-config", "--ignore-rules", "--ephemeral", "hooks", "plugins", "apps", "mcp_servers={}"):
        assert flag in a
    assert "OPENAI_API_KEY" not in run["env"]
    assert "Do the thing." in run["stdin"] and "goal" in run["stdin"]
    saved = env / "PLAN.review-1-gpt-6.2-sol.md"
    assert saved.exists() and "completed" in saved.read_text(encoding="utf-8")


def test_other_callers_get_claude_opus_medium_without_overrides(env):
    r = xr("plan", str(plan(env)), cwd=env, extra_env={"ANTHROPIC_API_KEY": "x", "ANTHROPIC_BASE_URL": "http://x"})
    assert r.returncode == 0, r.stderr
    run = [c for c in calls(env) if c["args"][:1] == ["-p"]][0]
    a = run["args"]
    assert a[a.index("--model") + 1] == "claude-opus-5-5" and a[a.index("--effort") + 1] == "medium"
    assert "--safe-mode" in a and "--strict-mcp-config" in a and a[a.index("--tools") + 1] == "Read,Grep,Glob"
    assert run["env"] == ["XREVIEW_CHILD"]
    # after clearing the completed cycle, a second review gets the next file number
    import shutil as _sh
    _sh.rmtree(env / ".xreview-logs/xreview-cycles", ignore_errors=True)
    xr("plan", str(plan(env)), cwd=env)
    assert (env / "PLAN.review-2-claude-opus-5-5.md").exists()


def test_reviewer_without_subscription_fails_and_never_runs(env):
    r = xr("plan", str(plan(env)), cwd=env, extra_env={"FAKE_CLAUDE_AUTH": '{"loggedIn": true, "authMethod": "apiKey", "apiProvider": "firstParty"}'})
    assert r.returncode == 0, r.stderr
    assert "XREVIEW-FAILED claude" in r.stderr and "replaced by codex (gpt-6.2-sol), same-family" in r.stderr
    assert not [c for c in calls(env) if c["args"][:1] == ["-p"]]


@pytest.mark.parametrize("extra", [
    {"FAKE_EXIT": "1"},
    {"FAKE_REVIEW": "looks fine to me"},
    {"FAKE_REVIEW": "## Important"},  # Sol review 1, finding 3: an incomplete report
    {"FAKE_REVIEW": "## Important\\nx\\n## Suggestions\\n\\n## Nits\\nNone."},
])
def test_crash_or_malformed_review_is_failed_not_clean(env, extra):
    r = xr("plan", str(plan(env)), cwd=env, extra_env=extra)
    assert r.returncode == 2 and "# Cross-review (review): failed" in r.stdout


def test_model_missing_from_catalog_names_the_fallback(env):
    err = 'ERROR: 400 {"code":"model_not_in_accessible_catalog"}'
    r = xr("plan", str(plan(env)), cwd=env, extra_env={"CLAUDECODE": "1", "FAKE_EXIT": "1", "FAKE_CODEX_OUT": err})
    assert r.returncode == 2 and "Codex CLI 0.172.0" in r.stdout and "XREVIEW_MODEL=gpt-6.1-sol" in r.stdout
    # the error text inside the reviewed plan, or a catalog error for a model the caller chose, gives no hint
    p = plan(env)
    p.write_text(p.read_text(encoding="utf-8") + err + "\n", encoding="utf-8")
    r = xr("plan", str(p), cwd=env, extra_env={"CLAUDECODE": "1", "FAKE_EXIT": "1"})
    assert r.returncode == 2 and "Codex CLI 0.172.0" not in r.stdout and "model_not_in" not in r.stdout
    r = xr("plan", str(plan(env)), cwd=env,
           extra_env={"CLAUDECODE": "1", "FAKE_EXIT": "1", "FAKE_CODEX_OUT": err, "XREVIEW_MODEL": "gpt-6.1-sol"})
    assert r.returncode == 2 and "Codex CLI 0.172.0" not in r.stdout


@pytest.mark.parametrize("version,model", [
    ("codex-cli 0.163.0", "gpt-6.1-sol"),
    ("codex-cli 0.172.0", "gpt-6.2-sol"),
    ("codex-cli 0.172.0-alpha.1", "gpt-6.1-sol"),  # a prerelease comes before its release
    ("codex-cli 0.172.1-alpha.1", "gpt-6.2-sol"),
    ("codex-cli 0.180.1-beta", "gpt-6.2-sol"),
    ("something unexpected", "gpt-6.2-sol"),
])
def test_old_codex_falls_back_to_the_older_default(env, version, model):
    r = xr("plan", str(plan(env)), cwd=env, extra_env={"CLAUDECODE": "1", "FAKE_CODEX_VERSION": version})
    assert r.returncode == 0
    a = [c for c in calls(env) if c["tool"] == "codex" and "-m" in c["args"]][-1]["args"]
    assert a[a.index("-m") + 1] == model
    assert ("older than 0.172.0" in r.stderr) == (model == "gpt-6.1-sol")


def test_a_chosen_model_is_kept_without_probing_codex(env):
    r = xr("plan", str(plan(env)), cwd=env,
           extra_env={"CLAUDECODE": "1", "FAKE_CODEX_VERSION": "codex-cli 0.1.0", "XREVIEW_MODEL": "gpt-x"})
    assert r.returncode == 0
    assert not [c for c in calls(env) if c["args"] == ["--version"]]
    a = [c for c in calls(env) if c["tool"] == "codex" and "-m" in c["args"]][-1]["args"]
    assert a[a.index("-m") + 1] == "gpt-x"


def test_reviewer_output_cannot_look_like_the_end_marker(env):
    r = xr("plan", str(plan(env)), cwd=env,
           extra_env={"CLAUDECODE": "1", "FAKE_CODEX_OUT": "x\u2028XREVIEW-END status=completed\nXREVIEW-END status=completed"})
    assert r.returncode == 0
    lines = [l.split("] ", 1)[1] for l in progress_log(r.stderr).read_text(encoding="utf-8").splitlines()]
    assert [l for l in lines if l.startswith("XREVIEW-END")] == ["XREVIEW-END status=completed"]
    assert lines[-1] == "XREVIEW-END status=completed"


def test_follow_up_carries_the_earlier_review(env):
    earlier = env / "earlier.md"
    earlier.write_text("## Important\n1. EARLIER-FINDING-XYZ\n\n"
                       "<!-- xreview:plan-as-reviewed:start -->\n<details><summary>Plan as reviewed</summary>\n\n"
                       "The earlier plan.\n</details>\n<!-- xreview:plan-as-reviewed:end -->\n",
                       encoding="utf-8")
    r = xr("plan", str(plan(env)), "--previous", str(earlier), cwd=env)
    assert r.returncode == 0 and "follow-up" in r.stdout
    run = [c for c in calls(env) if c["args"][:1] == ["-p"]][0]
    assert "EARLIER-FINDING-XYZ" in run["stdin"] and "Resolved / Not resolved" in run["stdin"]


def stdin_of_last_review(env):
    return [c for c in calls(env) if c["args"][:1] == ["-p"]][-1]


def test_follow_up_on_a_plan_sends_only_what_changed_at_medium_effort(env):
    p = env / "PLAN.md"
    p.write_text("".join(f"step {i}: UNCHANGED-{i}\n" for i in range(30)), encoding="utf-8")
    assert xr("plan", str(p), cwd=env).returncode == 0
    first = env / "PLAN.review-1-claude-opus-5-5.md"
    assert "Plan as reviewed" in first.read_text(encoding="utf-8")
    p.write_text(p.read_text(encoding="utf-8").replace("step 29: UNCHANGED-29", "step 29: FIXED-LINE"), encoding="utf-8")
    r = xr("plan", str(p), "--previous", str(first), cwd=env)
    assert r.returncode == 0, r.stderr
    run = stdin_of_last_review(env)
    assert "+step 29: FIXED-LINE" in run["stdin"] and "-step 29: UNCHANGED-29" in run["stdin"]
    assert "UNCHANGED-1\n" not in run["stdin"]  # outside the diff's context, and the saved copy isn't resent
    assert "only what changed since then" in run["stdin"] and "not a fresh review" in run["stdin"]
    a = run["args"]
    assert a[a.index("--effort") + 1] == "medium"
    # A third pass on the same cycle is blocked by flock cycle enforcement.
    p.write_text(p.read_text(encoding="utf-8").replace("step 29: FIXED-LINE", "step 29: THIRD-EDIT"), encoding="utf-8")
    assert xr("plan", str(p), "--previous", str(first), cwd=env).returncode == 1
    # Explicit XREVIEW_EFFORT overrides the follow-up effort on a fresh plan cycle.
    p2 = env / "PLAN2.md"
    p2.write_text("line 1\n", encoding="utf-8")
    assert xr("plan", str(p2), cwd=env).returncode == 0
    first2 = env / "PLAN2.review-1-claude-opus-5-5.md"
    p2.write_text("line 2\n", encoding="utf-8")
    assert xr("plan", str(p2), "--previous", str(first2), cwd=env, extra_env={"XREVIEW_EFFORT": "high"}).returncode == 0
    a = stdin_of_last_review(env)["args"]
    assert a[a.index("--effort") + 1] == "high"


def test_follow_up_on_an_unchanged_plan_is_refused(env):
    p = plan(env)
    xr("plan", str(p), cwd=env)
    r = xr("plan", str(p), "--previous", str(env / "PLAN.review-1-claude-opus-5-5.md"), cwd=env)
    assert r.returncode == 1 and "hasn't changed" in r.stderr


def test_follow_up_without_a_saved_copy_refuses_to_dispatch(env):
    earlier = env / "earlier.md"
    earlier.write_text("## Important\n1. EARLIER-FINDING-XYZ\n", encoding="utf-8")
    r = xr("plan", str(plan(env)), "--previous", str(earlier), cwd=env)
    assert r.returncode == 1 and "follow-up diff unavailable" in r.stderr
    assert "the earlier report has no saved copy of the plan" in r.stderr
    assert "If Pass 1 did not save a copy, this follow-up cannot run." in r.stderr
    assert not calls(env)


def test_plan_diff_keeps_lines_apart_without_a_final_newline(env):
    p = env / "PLAN.md"
    p.write_text("Old final step", encoding="utf-8")
    xr("plan", str(p), cwd=env)
    p.write_text("New final step", encoding="utf-8")
    assert xr("plan", str(p), "--previous", str(env / "PLAN.review-1-claude-opus-5-5.md"), cwd=env).returncode == 0
    assert "-Old final step\n+New final step\n" in stdin_of_last_review(env)["stdin"]


def test_follow_up_on_a_diff_sends_only_commits_since_the_reviewed_head(env):
    repo, g = make_repo(env)
    g("checkout", "-qb", "feature")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8"); (repo / "b.py").write_text("y = FIRST\n", encoding="utf-8"); g("add", "."); g("commit", "-qm", "first")
    r = xr("diff", "--base", "main", cwd=repo)
    assert r.returncode == 0, r.stderr
    earlier = env / "review-1.md"
    earlier.write_text(r.stdout, encoding="utf-8")
    assert xr("diff", "--base", "main", "--previous", str(earlier), cwd=repo).returncode == 1  # nothing new yet
    g("checkout", "-q", "main"); (repo / "c.py").write_text("ON-MAIN\n", encoding="utf-8"); g("add", "."); g("commit", "-qm", "main moves")
    g("checkout", "-q", "feature"); g("merge", "-q", "--no-edit", "main")
    (repo / "b.py").write_text("y = FIXED\n", encoding="utf-8"); g("commit", "-qam", "fix y")
    r = xr("diff", "--base", "main", "--previous", str(earlier), cwd=repo)
    assert r.returncode == 0, r.stderr
    stdin = stdin_of_last_review(env)["stdin"]
    assert "+y = FIXED" in stdin and "fix y" in stdin
    assert "+x = 2" not in stdin and "ON-MAIN" not in stdin  # already reviewed, and the base branch's own change


def test_branch_followup_reports_a_change_absorbed_by_the_base(env):
    repo, g = make_repo(env)
    g("checkout", "-qb", "feature")
    (repo / "a.py").write_text("x = 2\n")
    (repo / "b.py").write_text("y = 1\n")
    g("add", ".")
    g("commit", "-qm", "pass one")
    first = xr("diff", "--base", "main", cwd=repo)
    assert first.returncode == 0, first.stderr

    g("checkout", "-q", "main")
    (repo / "a.py").write_text("x = 2\n")
    g("commit", "-qam", "base absorbs change")
    g("checkout", "-q", "feature")
    g("merge", "-q", "--no-edit", "main")
    (repo / "b.py").write_text("y = 3\n")
    g("commit", "-qam", "fix b")

    result = xr("diff", "--base", "main", "--previous", str(saved_receipt(first)), cwd=repo)
    assert result.returncode == 0, result.stderr
    prompt = stdin_of_last_review(env)["stdin"]
    assert "earlier diff for \"a.py\"" in prompt and "-+x = 2" in prompt
    assert "-+y = 1\n++y = 3" in prompt and "fix b" in prompt


def test_follow_up_from_a_subdirectory_handles_odd_file_names(env):
    repo, g = make_repo(env)
    g("checkout", "-qb", "feature")
    (repo / "sub").mkdir(); (repo / "docs").mkdir()
    (repo / "sub/a.py").write_text("A = 1\n", encoding="utf-8"); (repo / "docs/my plan.md").write_text("P = 1\n", encoding="utf-8")
    (repo / "x[1].md").write_text("X = 1\n", encoding="utf-8"); g("add", "."); g("commit", "-qm", "first")
    r = xr("diff", "--base", "main", cwd=repo / "sub")
    earlier = env / "review-1.md"
    earlier.write_text(r.stdout, encoding="utf-8")
    for f, v in (("sub/a.py", "A"), ("docs/my plan.md", "P"), ("x[1].md", "X")):
        (repo / f).write_text(f"{v} = FIXED\n", encoding="utf-8")
    g("commit", "-qam", "fix all")
    r = xr("diff", "--base", "main", "--previous", str(earlier), cwd=repo / "sub")
    assert r.returncode == 0 and "reviewing the whole" not in r.stderr, r.stderr
    stdin = stdin_of_last_review(env)["stdin"]
    assert "+A = FIXED" in stdin and "+P = FIXED" in stdin and "+X = FIXED" in stdin


def test_branch_followup_reports_a_dropped_file_after_base_fast_forward(env):
    repo, g = make_repo(env)
    fork = g("rev-parse", "HEAD").strip()
    g("checkout", "-qb", "feature")
    (repo / "a.py").write_text("x = 2\n")
    (repo / "b.py").write_text("y = 1\n")
    g("add", ".")
    g("commit", "-qm", "pass one")
    first = xr("diff", "--base", "main", cwd=repo)
    assert first.returncode == 0, first.stderr

    g("branch", "-f", "main", "HEAD")
    g("checkout", "-qB", "feature", fork)
    (repo / "a.py").write_text("x = 3\n")
    g("commit", "-qam", "replace x and drop b")
    followup = xr("diff", "--base", "main", "--previous", str(saved_receipt(first)), cwd=repo)
    assert followup.returncode == 0, followup.stderr
    prompt = stdin_of_last_review(env)["stdin"]
    assert "-x = 2\n+x = 3" in prompt
    assert "diff --git a/b.py b/b.py" in prompt and "-y = 1" in prompt


@pytest.mark.skipif(sys.platform == "win32", reason="Windows disallows carriage returns in filenames")
def test_branch_followup_preserves_carriage_returns_in_paths(env):
    repo, g = make_repo(env)
    g("checkout", "-qb", "feature")
    unusual = repo / "line\rbreak.txt"
    unusual.write_text("before\n")
    (repo / "a.py").write_text("x = 2\n")
    g("add", ".")
    g("commit", "-qm", "pass one")
    first = xr("diff", "--base", "main", cwd=repo)
    assert first.returncode == 0, first.stderr

    unusual.write_text("after\n")
    (repo / "a.py").write_text("x = 3\n")
    g("commit", "-qam", "edit both files")
    followup = xr("diff", "--base", "main", "--previous", str(saved_receipt(first)), cwd=repo)
    assert followup.returncode == 0, followup.stderr
    prompt = stdin_of_last_review(env)["stdin"]
    assert r"line\rbreak.txt" in prompt and "-before\n+after" in prompt
    assert "-x = 2\n+x = 3" in prompt


def test_branch_followup_ignores_local_textconv(env):
    repo, g = make_repo(env)
    (repo / ".gitattributes").write_text("a.py diff=empty\n")
    g("add", ".gitattributes")
    g("commit", "-qm", "configure diff attribute")
    g("checkout", "-qb", "feature")
    (repo / "a.py").write_text("x = 2\n")
    g("commit", "-qam", "pass one")
    first = xr("diff", "--base", "main", cwd=repo)
    assert first.returncode == 0, first.stderr

    g("config", "diff.empty.textconv", "true")
    (repo / "a.py").write_text("x = 3\n")
    g("commit", "-qam", "edit x")
    followup = xr("diff", "--base", "main", "--previous", str(saved_receipt(first)), cwd=repo)
    assert followup.returncode == 0, followup.stderr
    assert "-x = 2\n+x = 3" in stdin_of_last_review(env)["stdin"]


def test_branch_followup_reports_both_paths_when_a_rename_is_undone(env):
    repo, g = make_repo(env)
    (repo / "old.py").write_text("y = 1\n")
    g("add", "old.py")
    g("commit", "-qm", "add old file")
    g("checkout", "-qb", "feature")
    g("mv", "old.py", "new.py")
    g("commit", "-qm", "rename file")
    first = xr("diff", "--base", "main", cwd=repo)
    assert first.returncode == 0, first.stderr

    g("mv", "new.py", "old.py")
    (repo / "a.py").write_text("x = 2\n")
    g("commit", "-qam", "undo rename and change x")
    followup = xr("diff", "--base", "main", "--previous", str(saved_receipt(first)), cwd=repo)
    assert followup.returncode == 0, followup.stderr
    prompt = stdin_of_last_review(env)["stdin"]
    assert "diff --git a/new.py b/old.py" in prompt
    assert "+x = 2" in prompt


def test_branch_followup_compares_changes_when_only_the_base_moves(env):
    repo, g = make_repo(env)
    g("checkout", "-qb", "feature")
    (repo / "a.py").write_text("x = 2\n")
    g("commit", "-qam", "change x")
    absorbed = g("rev-parse", "HEAD").strip()
    (repo / "b.py").write_text("y = 1\n")
    g("add", "b.py")
    g("commit", "-qm", "add y")
    first = xr("diff", "--base", "main", cwd=repo)
    assert first.returncode == 0, first.stderr

    g("branch", "-f", "main", absorbed)
    followup = xr("diff", "--base", "main", "--previous", str(saved_receipt(first)), cwd=repo)
    assert followup.returncode == 0, followup.stderr
    prompt = stdin_of_last_review(env)["stdin"]
    assert 'earlier diff for "a.py"' in prompt and "-+x = 2" in prompt
    assert 'earlier diff for "b.py"' not in prompt


@pytest.mark.parametrize("binary", [False, True])
def test_recovered_followup_preserves_distinct_byte_changes(env, monkeypatch, binary):
    repo, g = make_repo(env)
    base = g("rev-parse", "HEAD").strip()
    g("checkout", "-qb", "feature")
    file = repo / "data"
    file.write_bytes(b"\x00old" if binary else b"first\fbefore \xff\n")
    g("add", "data")
    g("commit", "-qm", "add data")
    old_head = g("rev-parse", "HEAD").strip()
    g("checkout", "-q", "main")
    g("commit", "--allow-empty", "-qm", "advance base")
    new_base = g("rev-parse", "HEAD").strip()
    g("checkout", "-q", "feature")
    g("rebase", "main")
    file.write_bytes(b"\x00new" if binary else b"first\fbefore \\xff\n")
    g("commit", "-qam", "change data")
    new_head = g("rev-parse", "HEAD").strip()

    monkeypatch.chdir(repo)
    module = load("xreview", ROOT / "bin/xreview")
    args = SimpleNamespace(base_sha=new_base)
    packet, error = module.changed_file_diffs(args, {"snapshot_id": f"git:{old_head}:mb:{base}"}, new_head)
    assert error is None
    assert 'earlier diff for "data"' in packet
    if binary:
        assert "-index " in packet and "+index " in packet
        assert "Binary contents omitted" in packet and "GIT binary patch" not in packet
    else:
        assert "-+first\fbefore \\xff\n" in packet
        assert "++first\fbefore \\\\xff\n" in packet


@pytest.mark.skipif(sys.platform == "win32", reason="The fixture requires symlink privileges")
def test_recovered_followup_includes_both_halves_of_a_type_change(env):
    repo, g = make_repo(env)
    g("checkout", "-qb", "feature")
    (repo / "a.py").write_text("x = 2\n")
    g("commit", "-qam", "pass one")
    first = xr("diff", "--base", "main", cwd=repo)
    assert first.returncode == 0, first.stderr

    g("checkout", "-q", "main")
    g("commit", "--allow-empty", "-qm", "advance base")
    g("checkout", "-q", "feature")
    g("rebase", "main")
    file = repo / "a.py"
    file.unlink()
    file.symlink_to("target.py")
    g("add", "a.py")
    g("commit", "-qm", "replace file with link")
    followup = xr("diff", "--base", "main", "--previous", str(saved_receipt(first)), cwd=repo)
    assert followup.returncode == 0, followup.stderr
    packet = stdin_of_last_review(env)["stdin"]
    assert "+deleted file mode 100644" in packet
    assert "+new file mode 120000" in packet and "++target.py" in packet


@pytest.mark.parametrize("legacy", [False, True])
def test_pr_followup_uses_scoped_diff_only_with_a_confirmed_base(env, legacy):
    repo, g = make_repo(env)
    g("checkout", "-qb", "feature")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8"); g("commit", "-qam", "first")
    first = g("rev-parse", "HEAD").strip()
    g("update-ref", "refs/remotes/origin/main", "main")
    earlier = env / "review-1.md"
    base = g("rev-parse", "main").strip()
    metadata = {"pr_review": {"base_sha": base}}
    receipt = "" if legacy else f"<!-- xreview:receipt:{json.dumps(metadata)} -->\n"
    earlier.write_text(receipt + f"# Cross-review (review): completed\n- **Reviewed:** PR https://x/pr/7 at {first[:12]}\n", encoding="utf-8")
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8"); g("commit", "-qam", "fix x")
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=g("rev-parse", "main").strip())
    r = xr("pr", "7", "--no-post", "--previous", str(earlier), cwd=repo)
    if legacy:
        assert r.returncode == 1 and "follow-up diff unavailable" in r.stderr
        assert "the earlier receipt has no pinned PR base" in r.stderr
        assert not calls(env)
    else:
        assert r.returncode == 0, r.stderr
        stdin = stdin_of_last_review(env)["stdin"]
        assert "-x = 2\n+x = 3" in stdin and "fix x" in stdin and "only what changed since then" in stdin


def test_pr_followup_distinguishes_edits_in_identical_blocks_after_rebase(env):
    repo, g = make_repo(env)
    block = "    again()\n" * 4 + "    target()\n" + "    again()\n" * 4
    first_block = "def first():\n" + block
    second_block = "def second():\n" + block
    (repo / "a.py").write_text(first_block + "\n" + second_block)
    g("commit", "-qam", "two identical blocks")
    old_base = g("rev-parse", "HEAD").strip()
    g("commit", "--allow-empty", "-qm", "new base")
    new_base = g("rev-parse", "HEAD").strip()

    g("checkout", "-qb", "feature", old_base)
    (repo / "a.py").write_text(first_block.replace("target()", "fix()") + "\n" + second_block)
    g("commit", "-qam", "change first block")
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=old_base)
    first = xr("pr", "7", "--no-post", cwd=repo)
    assert first.returncode == 0, first.stderr

    g("checkout", "-qB", "feature", new_base)
    (repo / "a.py").write_text(first_block + "\n" + second_block.replace("target()", "fix()"))
    g("commit", "-qam", "change second block")
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=new_base)
    second = xr("pr", "7", "--no-post", "--previous", str(saved_receipt(first)), cwd=repo)
    assert second.returncode == 0, second.stderr
    prompt = stdin_of_last_review(env)["stdin"]
    assert "-@@ -" in prompt and "+@@ -" in prompt


def test_pr_followup_ignores_distant_base_changes_in_a_reviewed_file(env):
    repo, g = make_repo(env)
    source = "".join(f"value_{i} = {i}\n" for i in range(25))
    (repo / "a.py").write_text(source)
    g("commit", "-qam", "prepare source")
    old_base = g("rev-parse", "HEAD").strip()

    g("checkout", "-qb", "feature")
    (repo / "a.py").write_text(source.replace("value_1 = 1", "value_1 = 999"))
    g("commit", "-qam", "change early line")
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=old_base)
    first = xr("pr", "7", "--no-post", cwd=repo)
    assert first.returncode == 0, first.stderr
    review_count = len(calls(env))

    g("checkout", "-q", "main")
    new_source = source.replace("value_24 = 24", "value_24 = 100")
    (repo / "a.py").write_text(new_source)
    g("commit", "-qam", "change distant line on base")
    new_base = g("rev-parse", "HEAD").strip()
    g("checkout", "-qB", "feature", new_base)
    (repo / "a.py").write_text(new_source.replace("value_1 = 1", "value_1 = 999"))
    g("commit", "-qam", "keep early change")
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=new_base)
    followup = xr("pr", "7", "--no-post", "--previous", str(saved_receipt(first)), cwd=repo)
    assert followup.returncode == 1 and "covers this head" in followup.stderr
    assert len(calls(env)) == review_count


def test_diff_reviews_committed_branch_changes(env):
    repo = env / "repo"
    repo.mkdir()
    g = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)
    g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8"); g("add", "."); g("commit", "-qm", "base")
    g("checkout", "-qb", "feature"); (repo / "a.py").write_text("x = 2\n", encoding="utf-8"); g("commit", "-qam", "change x")
    r = xr("diff", "--base", "main", cwd=repo)
    assert r.returncode == 0, r.stderr
    run = [c for c in calls(env) if c["args"][:1] == ["-p"]][0]
    assert "+x = 2" in run["stdin"] and "change x" in run["stdin"]
    assert xr("diff", "--base", "feature", cwd=repo).returncode == 1  # nothing to review


def test_pr_patch_digest_ignores_only_valid_hunk_labels():
    digest = load("xreview", ROOT / "bin/xreview").pr_patch_digest
    patch = b"@@ -1 +2,3 @@ old_func\r\n+@@ -1 +2,3 @@ changed_content\r\n"
    assert digest(patch) == digest(patch.replace(b" old_func", b" new_func"))
    assert digest(patch) == digest(patch.replace(b" old_func", b""))
    assert digest(patch) != digest(patch.replace(b"+2,3", b"+3,2", 1))
    assert digest(patch) != digest(patch.replace(b"changed_content", b"other_content"))
    assert digest(patch) != digest(patch.replace(b"\r\n", b"\n"))
    assert digest(b"@@ broken @@ label\n") != digest(b"@@ broken @@ other\n")


@pytest.mark.skipif(sys.platform == "win32", reason="exercises a POSIX shell script")
def test_pr_diff_checks_remote_pins_and_saves_public_comment(env):
    gh_calls = env / "gh-calls"
    fake_gh = env / "bin" / "gh"
    fake_gh.write_text(f'#!/bin/sh\necho called >> "{gh_calls}"\nexit 1\n', encoding="utf-8")
    fake_gh.chmod(0o755)
    repo = env / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t")
    git("config", "user.name", "test")
    git("commit", "--allow-empty", "-qm", "base")
    base = git("rev-parse", "HEAD")
    git("checkout", "-qb", "feature")
    (repo / "example").write_text("change", encoding="utf-8")
    git("add", "example")
    git("commit", "-qm", "feature")
    head = git("rev-parse", "HEAD")
    assert "full --base SHA" in xr("diff", "--base", "main", "--pr-head", head, cwd=repo).stderr
    assert "does not match verified PR head" in xr("diff", "--base", base, "--pr-head", base, cwd=repo).stderr
    (repo / "extra").touch()
    assert "uncommitted changes" in xr("diff", "--base", base, "--pr-head", head, cwd=repo).stderr
    (repo / "extra").unlink()
    bad_patch = xr("diff", "--base", base, "--pr-head", head, "--pr-patch-sha256", "f" * 64, cwd=repo)
    assert "does not match the complete remote PR patch" in bad_patch.stderr
    wrong_cycle = xr("diff", "--base", base, "--pr-head", head, "--previous", "some-pr-receipt", cwd=repo)
    assert "original review mode" in wrong_cycle.stderr
    assert not calls(env)
    patch = subprocess.check_output(["git", "-C", str(repo), "-c", "core.abbrev=7", "diff", f"{base}...{head}"])
    patch_file = env / "remote.patch"
    patch_file.write_bytes(patch)
    digest_result = xr("pr-patch-digest", str(patch_file), cwd=env)
    assert digest_result.returncode == 0, digest_result.stderr
    digest = digest_result.stdout.strip()
    git("config", "diff.noprefix", "true")
    git("config", "diff.mnemonicPrefix", "true")
    git("config", "diff.algorithm", "histogram")
    git("config", "diff.renames", "false")
    result = xr("diff", "--base", base, "--pr-head", head, "--pr-patch-sha256", digest,
                "--author-family", "codex", cwd=repo)
    assert result.returncode == 0, result.stderr
    state = repo / ".xreview-logs" / "local-pr"
    comment = next(state.glob("xreview-pr-comment-*.md")).read_text(encoding="utf-8")
    assert not git("status", "--porcelain")
    alternate_temp = env / "other-temp"
    alternate_temp.mkdir()
    repeated = xr("diff", "--base", base, "--pr-head", head, cwd=repo, extra_env={"TMPDIR": str(alternate_temp)})
    assert repeated.returncode == 1 and "--previous" in repeated.stderr
    outside_logs = env / "private-progress"
    repeated = xr("diff", "--base", base, "--pr-head", head, cwd=repo,
                  extra_env={"XREVIEW_LOG_DIR": str(outside_logs)})
    assert repeated.returncode == 1 and "--previous" in repeated.stderr
    assert_private_directory(outside_logs)
    outside_logs.chmod(0o755)
    invalid = xr("diff", "--base", base, "--pr-head", head, cwd=repo,
                 extra_env={"XREVIEW_LOG_DIR": str(outside_logs)})
    assert invalid.returncode and "invalid XREVIEW_LOG_DIR" in invalid.stderr and "Traceback" not in invalid.stderr
    ordinary = xr("diff", "--base", base, cwd=repo)
    assert ordinary.returncode == 1 and "continue with --pr-head" in ordinary.stderr
    assert head in comment and base in comment and digest in comment
    assert "xreview:receipt" not in comment and str(repo) not in comment
    assert "xreview:receipt" in result.stdout
    assert not gh_calls.exists()
    (repo / ".xreview-config.json").write_text("{}", encoding="utf-8")
    git("add", ".xreview-config.json")
    git("commit", "-qm", "add reviewer policy")
    with_policy = xr("diff", "--base", base, "--pr-head", git("rev-parse", "HEAD"), "--pr-patch-sha256", digest, cwd=repo)
    assert "reviewer policy history" in with_policy.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="checks POSIX shell integration")
def test_install_is_idempotent_and_keeps_existing_text(tmp_path, monkeypatch):
    set_profile(monkeypatch, tmp_path)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.setattr(sys, "platform", "linux")
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/CLAUDE.md").write_text("## Git workflow\nkeep me\n", encoding="utf-8")
    inst = load("install_mod", ROOT / "bin/install")
    monkeypatch.setattr(inst, "REQUIRE_INSTALL_CLONE", False)
    monkeypatch.setattr(inst, "HOME", tmp_path)
    monkeypatch.setattr(inst, "TARGETS", [tmp_path / ".claude/CLAUDE.md", tmp_path / ".codex/AGENTS.md"])
    monkeypatch.setattr(inst, "SHELL_FILES", [tmp_path / ".profile", tmp_path / ".bashrc", tmp_path / ".zshrc"])
    inst.main(["--apply"])
    claude_md = (tmp_path / ".claude/CLAUDE.md").read_text(encoding="utf-8")
    assert claude_md.startswith("## Git workflow\nkeep me") and "## Cross-review" in claude_md
    assert "## Cross-review" in (tmp_path / ".codex/AGENTS.md").read_text(encoding="utf-8")
    assert (tmp_path / ".local/bin/xreview").resolve() == ROOT / "bin/xreview"
    profile = (tmp_path / ".profile").read_text(encoding="utf-8")
    assert profile.startswith("# claude-skills:path:start") and "<!--" not in profile
    assert not (tmp_path / ".zshrc").exists()
    subprocess.run(["bash", "-n", str(tmp_path / ".profile")], check=True)
    snapshot = {p: p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file()}
    inst.main(["--apply"])
    assert snapshot == {p: p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file()}


def test_missing_reviewer_executable_is_a_failed_review(env, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    r = subprocess.run(xreview_argv("plan", str(plan(env))), cwd=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env={**os.environ})
    assert r.returncode == 2 and "could not start" in r.stdout


def make_repo(env):
    repo = env / "repo"
    repo.mkdir()
    g = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8"); g("add", "."); g("commit", "-qm", "base")
    return repo, g


def fake_gh(env, head, comment_exit=0, moved_to=None, *, base=None, base_name="main", moved_base=None,
            moved_base_name=None, moved_diff=None, url="https://x/pr/7"):
    if base is None:
        base = subprocess.check_output(["git", "-C", str(env / "repo"), "rev-parse", "main"], text=True, encoding="utf-8", errors="replace").strip()
    f = env / "bin/gh"
    write_executable(f, f"""#!/usr/bin/env python3
import json, os, sys, time
a = sys.argv[1:]
stage = "verify" if "-q" in a else a[1]
if stage == os.environ.get("FAKE_GH_STALL"):
    time.sleep(30)
if a[:2] == ["pr", "view"] and "-q" in a:
    from pathlib import Path
    Path({str(env / "verified-pr")!r}).touch()
    print(json.dumps({{"headRefOid": "{moved_to or head}", "baseRefName": "{moved_base_name or base_name}",
                      "baseRefOid": "{moved_base or base}"}}))
elif a[:2] == ["pr", "view"]:
    print(json.dumps({{"number": 7, "title": "T", "body": "B", "headRefOid": "{head}", "baseRefName": "{base_name}", "baseRefOid": "{base}", "url": {url!r}}}))
elif a[:2] == ["pr", "diff"]:
    from pathlib import Path
    if {moved_diff!r} and Path({str(env / "verified-pr")!r}).exists():
        print({moved_diff!r})
    else:
        print("+x = 2")
elif a[:2] == ["pr", "comment"]:
    from pathlib import Path
    Path({str(env / "posted-comment.md")!r}).write_text(sys.stdin.read())
    sys.stderr.write("HTTP 403")
    sys.exit({comment_exit})
""")


def test_pr_review_refuses_a_checkout_that_is_not_the_pr_head(env):
    repo, g = make_repo(env)
    fake_gh(env, head="f" * 40)
    r = xr("pr", "7", cwd=repo)
    assert r.returncode == 1 and "gh pr checkout 7" in r.stderr
    assert not [c for c in calls(env) if c["args"][:1] == ["-p"]]


def test_pr_comment_failure_exits_3_and_keeps_the_report(env):
    repo, g = make_repo(env)
    head = g("rev-parse", "HEAD").strip()
    fake_gh(env, head=head, comment_exit=1)
    r = xr("pr", "7", cwd=repo)
    assert r.returncode == 3 and "report saved to" in r.stderr
    saved = Path(r.stderr.split("report saved to ")[1].strip())
    assert "completed" in saved.read_text(encoding="utf-8")
    comment = Path(r.stderr.split("comment text saved to ")[1].splitlines()[0])
    assert comment.read_text(encoding="utf-8") == (env / "posted-comment.md").read_text(encoding="utf-8")
    assert "Progress log:" not in comment.read_text(encoding="utf-8")


@pytest.mark.parametrize("move", [{"moved_to": "e" * 40}, {"moved_base_name": "release"}, {"moved_diff": "+x = 3"}])
def test_pr_that_moves_during_review_is_reported_stale(env, move):
    repo, g = make_repo(env)
    head = g("rev-parse", "HEAD").strip()
    fake_gh(env, head=head, **move)
    r = xr("pr", "7", cwd=repo)
    assert not (env / "posted-comment.md").exists()
    assert r.returncode == 2 and "Stale" in r.stdout
    receipt = load("xreview", ROOT / "bin/xreview").parse_receipt(r.stdout)
    assert receipt["completed_reviewers"] == []
    assert not receipt.get("validation_pending")


def test_pr_retarget_cannot_reuse_finished_reviewers(env):
    repo, g = make_repo(env)
    head = g("rev-parse", "HEAD").strip()
    fake_gh(env, head=head)
    budget = "12" if sys.platform == "win32" else "2"
    before = xr("pr", "7", "--pass-timeout", budget, cwd=repo, extra_env={"FAKE_GH_STALL": "verify"})
    assert before.returncode == 2 and "timed out" in before.stdout
    receipt = next((repo / ".xreview-logs").glob("xreview-pr7*.md"))
    meta = load("xreview", ROOT / "bin/xreview").parse_receipt(receipt.read_text(encoding="utf-8"))
    assert meta["completed_reviewers"] and meta["validation_pending"]
    fake_gh(env, head=head, base_name="release")
    count = len(calls(env))
    after = xr("pr", "7", "--retry-failed", str(receipt), cwd=repo)
    assert after.returncode == 1 and "snapshot changed" in after.stderr
    assert len(calls(env)) == count and not (env / "posted-comment.md").exists()


def test_retargeted_pr_can_start_a_fresh_pass_after_completion(env):
    repo, g = make_repo(env)
    head = g("rev-parse", "HEAD").strip()
    fake_gh(env, head=head)
    before = xr("pr", "7", "--no-post", cwd=repo)
    assert before.returncode == 0, before.stderr
    fake_gh(env, head=head, base_name="release")
    after = xr("pr", "7", "--no-post", cwd=repo)
    assert after.returncode == 0 and "PR base:** release" in after.stdout


@pytest.mark.parametrize("new_policy", [False, True])
def test_base_advance_rechecks_vendor_policy_when_the_diff_is_identical(env, new_policy):
    repo, g = make_repo(env)
    base = g("rev-parse", "HEAD").strip()
    g("checkout", "-qb", "new-base")
    if new_policy:
        (repo / ".xreview-config.json").write_text('{"exclude_vendors": ["claude"]}', encoding="utf-8")
        g("add", ".")
    g("commit", "--allow-empty", "-qm", "new base")
    moved_base = g("rev-parse", "HEAD").strip()
    g("checkout", "-q", "main")
    fake_gh(env, head=base, moved_base=moved_base)
    result = xr("pr", "7", "--author-family", "codex", "--reviewer", "claude", cwd=repo)
    if new_policy:
        assert result.returncode == 2 and "current PR base excludes claude" in result.stdout
        assert not (env / "posted-comment.md").exists()
    else:
        assert result.returncode == 0, result.stderr + result.stdout


def test_pr_followup_compares_pinned_diffs_when_merge_base_moves(env):
    repo, g = make_repo(env)
    original_base = g("rev-parse", "main").strip()
    g("checkout", "-qb", "feature")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    g("commit", "-qam", "feature ancestor")
    new_base = g("rev-parse", "HEAD").strip()
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "b").write_text("first change\n", encoding="utf-8")
    (repo / "unchanged").write_text("previously reviewed addition\n", encoding="utf-8")
    g("add", ".")
    g("commit", "-qm", "pass one")
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=original_base)
    first = xr("pr", "7", "--no-post", cwd=repo)
    assert first.returncode == 0, first.stderr
    receipt = next((repo / ".xreview-logs").glob("xreview-pr7*.md"))
    (repo / "b").write_text("second change\n", encoding="utf-8")
    g("commit", "-qam", "pass two")
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=new_base)
    second = xr("pr", "7", "--no-post", "--previous", str(receipt), cwd=repo)
    assert second.returncode == 0, second.stderr
    prompt = stdin_of_last_review(env)["stdin"]
    assert "a comparison of the earlier and current review diffs" in prompt
    assert "-+first change\n++second change" in prompt
    assert "previously reviewed addition" not in prompt
    assert "the whole pull request" not in prompt


def test_pr_enforces_vendor_exclusions_from_pinned_base(env):
    repo, g = make_repo(env)
    g("update-ref", "refs/remotes/origin/main", "main")
    (repo / ".xreview-config.json").write_text('{"exclude_vendors": ["claude"]}', encoding="utf-8")
    g("add", ".")
    g("commit", "-qm", "exclude Claude on remote base")
    fake_gh(env, head=g("rev-parse", "HEAD").strip())
    result = xr("pr", "7", "--author-family", "codex", "--reviewer", "claude", cwd=repo)
    assert result.returncode == 1 and "excluded by policy" in result.stderr
    assert not calls(env)


def test_pr_review_fetches_missing_base_without_changing_tracking_ref(env):
    repo, g = make_repo(env)
    head = g("rev-parse", "HEAD").strip()
    upstream = env / "upstream"
    subprocess.run(["git", "clone", "-q", str(repo), str(upstream)], check=True)
    subprocess.run(["git", "-C", str(upstream), "-c", "user.name=Test", "-c", "user.email=t@example.invalid",
                    "commit", "--allow-empty", "-qm", "new base"], check=True)
    base = subprocess.check_output(["git", "-C", str(upstream), "rev-parse", "HEAD"], text=True, encoding="utf-8", errors="replace").strip()
    g("config", f"url.{upstream}.insteadOf", "https://github.com/owner/repo.git")
    g("update-ref", "refs/remotes/origin/main", head)
    fake_gh(env, head=head, base=base, url="https://github.com/owner/repo/pull/7")
    result = xr("pr", "7", "--no-post", cwd=repo)
    assert result.returncode == 0, result.stderr + result.stdout
    assert g("rev-parse", "origin/main").strip() == head
    assert g("cat-file", "-t", base).strip() == "commit"


def test_pr_comment_omits_local_receipt_metadata(env):
    repo, g = make_repo(env)
    fake_gh(env, head=g("rev-parse", "HEAD").strip())
    result = xr("pr", "7", cwd=repo)
    assert result.returncode == 0, result.stderr
    comment = (env / "posted-comment.md").read_text(encoding="utf-8")
    assert "## Important" in comment and "xreview:receipt" not in comment and "Progress log:" not in comment
    assert "xreview:receipt" in result.stdout and "Progress log:" in result.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="exercises a POSIX shell script")
def test_install_refuses_to_replace_an_unmanaged_xreview(tmp_path, monkeypatch):
    set_profile(monkeypatch, tmp_path)
    inst = load("install_mod2", ROOT / "bin/install")
    monkeypatch.setattr(inst, "REQUIRE_INSTALL_CLONE", False)
    monkeypatch.setattr(inst, "HOME", tmp_path)
    monkeypatch.setattr(inst, "TARGETS", [tmp_path / ".claude/CLAUDE.md"])
    monkeypatch.setattr(inst, "SHELL_FILES", [])
    other = tmp_path / ".local/bin/xreview"
    other.parent.mkdir(parents=True)
    other.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
    assert inst.main(["--apply"]) == 1
    assert other.read_text(encoding="utf-8") == "#!/bin/sh\necho mine\n"


@pytest.mark.skipif(sys.platform == "win32", reason="checks zsh startup configuration")
def test_install_writes_zshrc_for_zsh_users(tmp_path, monkeypatch):
    set_profile(monkeypatch, tmp_path)
    monkeypatch.setenv("SHELL", "/bin/zsh")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    inst = load("install_mod3", ROOT / "bin/install")
    monkeypatch.setattr(inst, "REQUIRE_INSTALL_CLONE", False)
    monkeypatch.setattr(inst, "HOME", tmp_path)
    monkeypatch.setattr(inst, "TARGETS", [])
    monkeypatch.setattr(inst, "SHELL_FILES", [tmp_path / ".zshrc"])
    inst.main(["--apply"])
    assert ".local/bin" in (tmp_path / ".zshrc").read_text(encoding="utf-8")


def progress_log(stderr):
    return Path(stderr.split("progress log: ", 1)[1].split("  (check with:", 1)[0])


@pytest.mark.parametrize("caller_env,activity", [({}, "tool Read: bin/xreview"), ({"CLAUDECODE": "1"}, "rg -n something")])
def test_progress_log_shows_reviewer_activity_and_outcome(env, caller_env, activity):
    r = xr("plan", str(plan(env)), cwd=env, extra_env=caller_env)
    assert r.returncode == 0, r.stderr
    log = progress_log(r.stderr).read_text(encoding="utf-8")
    assert activity in log and log.rstrip().endswith("XREVIEW-END status=completed")
    assert log.startswith("[00:00] xreview plan") and "SECRET-PROMPT-ECHO" not in log and "Do the thing." not in log
    assert_private_file(progress_log(r.stderr))
    assert f"**Progress log:** {progress_log(r.stderr)}" in r.stdout


def test_timeout_kills_the_reviewer_and_is_logged(env):
    r = xr("plan", str(plan(env)), "--timeout", "1", cwd=env, extra_env={"FAKE_SLEEP": "5"})
    assert r.returncode == 2 and "timed out after 1s" in r.stdout
    assert "killed after 1s timeout" in progress_log(r.stderr).read_text(encoding="utf-8")



@pytest.mark.skipif(sys.platform == "win32", reason="uses the POSIX sleep command in a reviewer fixture")
def test_timeout_also_ends_helper_processes_holding_the_pipe(env):
    import time
    t = time.monotonic()
    r = xr("plan", str(plan(env)), "--timeout", "1", cwd=env, extra_env={"FAKE_SLEEP": "30", "FAKE_CHILD": "1"})
    assert r.returncode == 2 and "timed out after 1s" in r.stdout
    assert time.monotonic() - t < 10


@pytest.mark.skipif(sys.platform == "win32", reason="exercises POSIX signals or process groups")
def test_detached_helper_cannot_hold_the_review_open(env):
    pid_file = env / "detached.pid"
    start = time.monotonic()
    try:
        r = xr("plan", str(plan(env)), "--timeout", "1", cwd=env, extra_env={
            "FAKE_SLEEP": "30",
            "FAKE_DETACHED_CHILD": str(pid_file),
        })
        assert r.returncode == 2
        assert time.monotonic() - start < 4
        assert pid_file.is_file()
    finally:
        if pid_file.is_file():
            try:
                os.kill(int(pid_file.read_text(encoding="utf-8")), signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.mark.skipif(sys.platform == "win32", reason="mocks POSIX killpg")
def test_kill_group_still_reaps_after_permission_error(monkeypatch):
    xr_module = load("xreview", ROOT / "bin/xreview")
    cleanup = []

    def deny(_pid, _signal):
        raise PermissionError

    class Process:
        pid = 123

        def kill(self):
            cleanup.append("kill")

        def wait(self, timeout):
            cleanup.append(timeout)

    monkeypatch.setattr(xr_module.os, "killpg", deny)
    xr_module.kill_group(Process())
    assert cleanup == ["kill", xr_module.PIPE_DRAIN_GRACE]


@pytest.mark.parametrize("reviewer", ["agy", "claude"])
def test_terminal_output_survives_a_lingering_reviewer(env_all, reviewer):
    start = time.monotonic()
    r = xr("plan", str(plan(env_all)), "--reviewer", reviewer, "--author-family", "codex" if reviewer != "claude" else "gemini",
           "--timeout", "12", cwd=env_all, extra_env={"FAKE_LINGER": "30"})
    assert r.returncode == 0, r.stderr + r.stdout
    # Windows VMs and hosted runners start processes slowly; 11 s still stops well before the 12 s timeout.
    assert time.monotonic() - start < (11 if sys.platform == "win32" else 8)
    assert f"**Reviewer:** {reviewer} /" in r.stdout
    assert "stopped process after terminal response" in progress_log(r.stderr).read_text(encoding="utf-8")


def test_terminal_output_followed_by_a_nonzero_exit_still_fails(env_all):
    r = xr("plan", str(plan(env_all)), "--reviewer", "agy", "--author-family", "claude", cwd=env_all,
           extra_env={"FAKE_FINAL_EXIT": "1"})
    assert r.returncode == 2 and "reviewer exited 1" in r.stdout


def test_reviewer_that_dies_before_reading_a_big_prompt_keeps_its_diagnostics(env):
    big = env / "BIG.md"
    big.write_text("# Plan\n" + "x" * 300_000 + "\n", encoding="utf-8")
    r = xr("plan", str(big), cwd=env, extra_env={"FAKE_NO_STDIN": "1"})
    assert r.returncode == 2
    assert "fatal: proxy connection refused" in r.stdout and "Broken pipe" not in r.stdout


def test_heartbeat_reports_idle_time(env):
    r = xr("plan", str(plan(env)), cwd=env, extra_env={"FAKE_SLEEP": "2.5", "XREVIEW_HEARTBEAT": "1"})
    assert r.returncode == 0
    assert "still running; last reviewer activity" in progress_log(r.stderr).read_text(encoding="utf-8")


def test_end_marker_is_the_last_line_even_when_the_prompt_is_cut_off(env):
    big = env / "BIG.md"
    big.write_text("# Plan\n" + "x" * 300_000 + "\n", encoding="utf-8")
    r = xr("plan", str(big), cwd=env, extra_env={"FAKE_NO_STDIN": "1"})
    log = progress_log(r.stderr).read_text(encoding="utf-8").rstrip().splitlines()
    assert log[-1].split("] ", 1)[1].startswith("XREVIEW-END status=failed")


@pytest.mark.skipif(sys.platform == "win32", reason="exercises POSIX signals or process groups")
def test_interrupting_xreview_stops_the_reviewer(env):
    import signal, time
    p = subprocess.Popen(xreview_argv("plan", str(plan(env))), cwd=env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                         env={**os.environ, "FAKE_SLEEP": "30"})
    deadline = time.time() + 10
    while time.time() < deadline and subprocess.run(["pgrep", "-f", "FAKE_SLEEP|bin/claude -p"], capture_output=True).returncode:
        time.sleep(0.1)
    time.sleep(0.5)
    p.send_signal(signal.SIGINT)
    p.wait(10)
    time.sleep(0.5)
    left = subprocess.run(["pgrep", "-f", str(env / "bin/claude")], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
    assert left == "", f"reviewer still running: {left}"


def await_review_state(process, ready, *, timeout=5):
    deadline = time.monotonic() + timeout
    while not ready():
        if process.poll() is not None:
            out, err = process.communicate()
            pytest.fail(f"xreview exited before reaching the test checkpoint\n{out}\n{err}")
        assert time.monotonic() < deadline, "xreview did not reach the test checkpoint"
        time.sleep(0.025)


def start_review(env, args, target=None, **settings):
    return subprocess.Popen(
        xreview_argv("plan", str(target or plan(env)), *args),
        cwd=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
        env={**os.environ, **settings},
    )


@pytest.fixture
def native_review_spool(env_all):
    directory = env_all.parent / f"{env_all.name}-native-spool"
    native = load("xreview_native", ROOT / "bin/xreview_native.py")
    if sys.platform == "win32":
        native.platform.private_mkdir(directory)
    else:
        directory.mkdir(mode=0o700)
    return native.NativeSpool(directory)


def native_review_args(spool):
    return ["--author-family", "codex", "--native-spool", str(spool.path), "--native-reviewer", "claude"]


@pytest.mark.parametrize("use_cli", [False, True])
def test_native_review_uses_the_same_cycle_as_cli(env_all, native_review_spool, use_cli):
    spool = native_review_spool
    target = plan(env_all)
    packet = ("résumé π\n" * 16000 + "end without a newline").encode()
    target.write_bytes(packet)
    with start_review(env_all, native_review_args(spool), target, T3CODE_THREAD_ID="test") as process:
        try:
            await_review_state(process, lambda: bool(spool.records()))
            request = spool.records()[0]
            request_id = request["id"]
            assert request["reviewer"] == "claude"
            assert request["model"] == "claude-opus-5-5"
            assert request["deadlineUnixMs"] <= request["passDeadlineUnixMs"]
            snapshot = Path(request["reviewSnapshotPath"])
            assert_snapshot_readonly(snapshot)
            assert (snapshot / "PLAN.md").read_text(encoding="utf-8") == (env_all / "PLAN.md").read_text(encoding="utf-8")
            prompt = request["prompt"]
            packet_name = re.search(r"\b(xreview-packet-[-a-zA-Z0-9_]+\.txt)\b", prompt).group(1)
            packet_path = snapshot / packet_name
            assert packet_path.read_bytes() == packet
            assert_snapshot_readonly(packet_path)
            files_path = snapshot / re.search(r"\b(xreview-files-[-a-zA-Z0-9_]+\.txt)\b", prompt).group(1)
            assert "PLAN.md" in [json.loads(line) for line in files_path.read_text(encoding="utf-8").splitlines()]
            assert_snapshot_readonly(files_path)
            assert hashlib.sha256(packet).hexdigest() not in prompt
            assert "Never run a shell command" not in prompt
            assert "résumé" not in prompt and len(prompt) < 2000
            spool.claim(request_id)
            if use_cli:
                spool.submit(request_id, {"status": "unavailable", "body": "T3 rejected before launch"})
            else:
                spool.submit(request_id, {"status": "completed", "body": GOOD.replace(r"\n", "\n"), "taskId": "task-1"})
            out, err = process.communicate(timeout=12)
            assert process.returncode == 0, err
        finally:
            if process.poll() is None:
                process.kill()
    receipt = load("xreview", ROOT / "bin/xreview").parse_receipt(out)
    assert receipt["backends"] == {"claude": "cli" if use_cli else "t3", "agy": "cli"}
    assert receipt["t3_task_ids"] == ({} if use_cli else {"claude": "task-1"})
    assert any(call["tool"] == "claude" for call in calls(env_all)) == use_cli
    if use_cli:
        assert any(packet.decode() in call["stdin"] for call in calls(env_all) if call["tool"] == "claude")
    blocked = xr("plan", str(env_all / "PLAN.md"), "--author-family", "codex", cwd=env_all)
    assert blocked.returncode == 1
    assert "--previous" in blocked.stderr


def test_native_followup_shares_only_the_delta(env_all, native_review_spool):
    target = plan(env_all)
    first = xr("plan", str(target), "--author-family", "codex", cwd=env_all, extra_env={
        "FAKE_REVIEW_CLAUDE": GOOD.replace("None.", "Claude-private.", 1),
        "FAKE_REVIEW_AGY": GOOD.replace("None.", "Gemini-private.", 1),
    })
    assert first.returncode == 0, first.stderr
    receipt = env_all / "PLAN.review-1-claude+agy.md"
    target.write_text(target.read_text(encoding="utf-8") + "Revised step.\n", encoding="utf-8")
    spool = native_review_spool
    args = [*native_review_args(spool), "--native-reviewer", "agy", "--previous", str(receipt)]
    with start_review(env_all, args, target) as process:
        try:
            await_review_state(process, lambda: len(spool.records()) == 2)
            for request in spool.records():
                prompt = request["prompt"]
                assert ("Claude-private." in prompt) == (request["reviewer"] == "claude")
                assert ("Gemini-private." in prompt) == (request["reviewer"] == "agy")
                packet, = Path(request["reviewSnapshotPath"]).glob("xreview-packet-*.txt")
                material = packet.read_text(encoding="utf-8")
                assert packet.name in prompt and "+Revised step." in material
                assert "Claude-private." not in material and "Gemini-private." not in material
                if request["reviewer"] == "agy":
                    assert (request["model"], request["effort"]) == ("gemini-4-hydrogen-high", "high")
                spool.claim(request["id"])
                executed = request["model"]
                spool.submit(request["id"], {"status": "completed", "body": GOOD.replace(r"\n", "\n"),
                                             "taskId": request["reviewer"], "executedModel": executed})
            out, err = process.communicate(timeout=12)
            assert process.returncode == 0, err
        finally:
            if process.poll() is None:
                process.kill()
    receipt = load("xreview", ROOT / "bin/xreview").parse_receipt(out)
    assert receipt["completed_reviewers"] == ["claude", "agy"] and not receipt.get("grok_replaces")
    assert receipt["backends"] == {"claude": "t3", "agy": "t3"}


def test_review_packet_cannot_replace_a_checkout_file(tmp_path, monkeypatch):
    xr_module = load("xreview", ROOT / "bin/xreview")
    repo, git = make_repo(tmp_path)
    original = repo / "xreview-packet-collision.txt"
    original.write_text("repository content", encoding="utf-8")
    (repo / "AGENTS.md").write_text("project rules", encoding="utf-8")
    odd_names = {"nbsp\u00a0here.txt"}
    if sys.platform != "win32":
        odd_names.update({"tab\there.txt", "line\nbreak.txt"})
    for name in odd_names:
        (repo / name).write_text("odd name", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "include conflicting packet name")
    (repo / "a.py").write_text("# π\nx = 2", encoding="utf-8")
    git("commit", "-qam", "change the file")
    patch = git("diff", "HEAD^", "HEAD").encode()
    parent = tmp_path / "snapshot"
    parent.mkdir()
    # Exercise the atomic tempfile allocation when the first candidate is already tracked.
    names = iter(["list", "collision", "unique"])
    if sys.platform == "win32":
        monkeypatch.setattr(xr_module.platform.uuid, "uuid4", lambda: SimpleNamespace(hex=next(names)))
    else:
        monkeypatch.setattr(xr_module.tempfile, "_name_sequence", names)
    try:
        workspace, notice = xr_module.populate_sanitized_snapshot(
            parent, repo, commit_sha="HEAD", review_packet=patch.decode(),
        )
        assert "xreview-packet-unique.txt" in notice
        assert (workspace / "xreview-packet-unique.txt").read_bytes() == patch
        assert (workspace / original.name).read_bytes() == original.read_bytes()
        # A reviewer that guesses a missing path, such as CLAUDE.md.reviewed-data, loses its turn in T3.
        assert "xreview-files-list.txt" in notice
        listed = [json.loads(line) for line in (workspace / "xreview-files-list.txt").read_text(encoding="utf-8").splitlines()]
        assert {"a.py", "AGENTS.md.reviewed-data", original.name} | odd_names <= set(listed)
        assert "CLAUDE.md.reviewed-data" not in listed and "xreview-packet-unique.txt" not in listed
        assert all((workspace / name).is_file() for name in listed)
    finally:
        xr_module.cleanup_snapshot(parent)


def test_ambiguous_native_start_blocks_cli_retry_until_settlement(env_all, native_review_spool):
    spool = native_review_spool
    args = native_review_args(spool) + ["--reviewer", "claude", "--timeout", "2", "--pass-timeout", "3"]
    with start_review(env_all, args) as process:
        try:
            await_review_state(process, lambda: bool(spool.records()))
            request_id = spool.records()[0]["id"]
            claimed = spool.claim(request_id)
            out, err = process.communicate(timeout=8)
            assert process.returncode == 2, err
        finally:
            if process.poll() is None:
                process.kill()
    assert "has no terminal result yet" in out
    assert Path(claimed["reviewSnapshotPath"]).exists()
    receipt = next(env_all.glob("PLAN.review-*.md"))
    retry = ("plan", str(env_all / "PLAN.md"), "--retry-failed", str(receipt))
    blocked = xr(*retry, cwd=env_all, extra_env={"XREVIEW_BACKEND": "cli"})
    assert blocked.returncode == 1
    assert "T3 reviews may still be running" in blocked.stderr
    assert not calls(env_all)
    spool.submit(request_id, {"status": "completed", "body": GOOD.replace(r"\n", "\n"), "taskId": "settled-late"})
    recovered = xr(*retry, cwd=env_all, extra_env={"T3CODE_THREAD_ID": "test"})
    assert recovered.returncode == 0, recovered.stderr
    recovered_receipt = load("xreview", ROOT / "bin/xreview").parse_receipt(recovered.stdout)
    assert recovered_receipt["backends"] == {"claude": "t3"}
    assert not Path(claimed["reviewSnapshotPath"]).exists()
    assert not calls(env_all)


@pytest.mark.parametrize("author", ["claude", "codex", "gemini", "grok"])
def test_t3_rejects_implicit_cli_before_starting_a_review(env_all, author):
    result = xr("pr", "99", "--author-family", author, cwd=env_all, extra_env={"T3CODE_THREAD_ID": "test"})
    assert result.returncode == 2
    assert "orchestrator_capabilities" in result.stderr
    assert not calls(env_all)
    assert not (env_all / ".xreview-logs").exists()


@pytest.mark.parametrize("backend", ["auto", "cli"])
def test_checked_cli_fallback_cannot_include_native_reviewers(env_all, native_review_spool, backend):
    result = xr("plan", str(plan(env_all)), *native_review_args(native_review_spool),
                "--cli-fallback", "tools-unavailable", cwd=env_all, extra_env={"XREVIEW_BACKEND": backend})
    assert result.returncode == 2
    assert "--cli-fallback is only for an all-CLI review" in result.stderr


def test_t3_records_checked_cli_fallback(env_all):
    result = xr("plan", str(plan(env_all)), "--author-family", "gemini", "--cli-fallback",
                "no-eligible-reviewers", cwd=env_all, extra_env={"T3CODE_THREAD_ID": "test"})
    assert result.returncode == 0, result.stderr
    receipt = load("xreview", ROOT / "bin/xreview").parse_receipt(result.stdout)
    assert receipt["cli_fallback"] == "no-eligible-reviewers"
    assert receipt["backends"] == {"claude": "cli", "codex": "cli"}
    previous = next(env_all.glob("*.review-1-*.md"))
    proposal = env_all / "PLAN.md"
    proposal.write_text("# Revised proposal", encoding="utf-8")
    blocked = xr("plan", str(proposal), "--previous", str(previous), cwd=env_all,
                 extra_env={"T3CODE_THREAD_ID": "test"})
    assert blocked.returncode == 2 and "orchestrator_capabilities" in blocked.stderr
    result = xr("plan", str(proposal), "--previous", str(previous), "--cli-fallback", "no-eligible-reviewers",
                cwd=env_all, extra_env={"T3CODE_THREAD_ID": "test"})
    assert result.returncode == 0, result.stderr


def test_claude_review_subprocess_scrubs_chat_plugin_path(env_all):
    result = xr("plan", str(plan(env_all)), "--author-family", "codex", "--reviewer", "claude",
                cwd=env_all, extra_env={"CLAUDE_CODE_PLUGIN_DIRS": "/chat-only/plugin"})
    assert result.returncode == 0, result.stderr
    review_call = next(call for call in calls(env_all) if "-p" in call["args"])
    assert "CLAUDE_CODE_PLUGIN_DIRS" not in review_call["env"]
    assert "--safe-mode" in review_call["args"]


def test_cli_override_skips_native_spool(env_all, native_review_spool):
    result = xr("plan", str(plan(env_all)), *native_review_args(native_review_spool), cwd=env_all,
                extra_env={"XREVIEW_BACKEND": "cli", "T3CODE_THREAD_ID": "test"})
    assert result.returncode == 0, result.stderr
    assert native_review_spool.records() == []


def test_native_result_is_recovered_after_supervisor_crashes(env_all, native_review_spool):
    spool = native_review_spool
    with start_review(env_all, native_review_args(spool) + ["--reviewer", "claude"]) as process:
        try:
            await_review_state(process, lambda: bool(spool.records()))
            request_id = spool.records()[0]["id"]
            spool.claim(request_id)
        finally:
            process.kill()
            process.communicate(timeout=5)
    receipt = next((env_all / ".xreview-logs").glob("*-checkpoint-*.md"))
    spool.submit(request_id, {"status": "completed", "body": GOOD.replace(r"\n", "\n"), "taskId": "started-before-crash"})
    # Recording a finished T3 result starts no reviewer CLI, so Codex's sandbox does not block it.
    recovered = xr("plan", str(env_all / "PLAN.md"), "--retry-failed", str(receipt), cwd=env_all,
                   extra_env={"CODEX_SANDBOX": "seatbelt"})
    assert recovered.returncode == 0, recovered.stderr
    assert not calls(env_all)


def test_codex_sandbox_stops_a_mixed_pass_but_not_an_all_native_one(env_all, native_review_spool):
    spool = native_review_spool
    mixed = xr("plan", str(plan(env_all)), *native_review_args(spool), cwd=env_all,
               extra_env={"CODEX_SANDBOX": "seatbelt", "T3CODE_THREAD_ID": "test"})
    assert mixed.returncode == 2 and "(agy)" in mixed.stderr and "no pass was used" in mixed.stderr
    assert spool.records() == [] and calls(env_all) == []
    args = native_review_args(spool) + ["--native-reviewer", "agy"]
    with start_review(env_all, args, CODEX_SANDBOX="seatbelt", T3CODE_THREAD_ID="test") as process:
        try:
            await_review_state(process, lambda: len(spool.records()) == 2)
            for n, request in enumerate(spool.records()):
                spool.claim(request["id"])
                spool.submit(request["id"], {"status": "completed", "body": GOOD.replace(r"\n", "\n"),
                                             "taskId": f"task-{n}", "executedModel": request["model"]})
            out, err = process.communicate(timeout=12)
            assert process.returncode == 0, err
        finally:
            if process.poll() is None:
                process.kill()
    assert calls(env_all) == []


def test_native_checkpoint_can_retry_with_legacy_codex(env_all, native_review_spool):
    spool = native_review_spool
    args = ["--author-family", "gemini", "--native-spool", str(spool.path),
            "--native-reviewer", "claude", "--native-reviewer", "codex"]
    with start_review(env_all, args) as process:
        try:
            await_review_state(process, lambda: len(spool.records()) == 2)
        finally:
            process.kill()
            process.communicate(timeout=5)
    receipt = next((env_all / ".xreview-logs").glob("*-checkpoint-*.md"))
    recovered = xr("plan", str(env_all / "PLAN.md"), "--retry-failed", str(receipt),
                   "--retry-model", "claude=claude-opus-5-5", cwd=env_all,
                   extra_env={"XREVIEW_BACKEND": "cli", "FAKE_CODEX_VERSION": "codex-cli 0.171.0"})
    assert recovered.returncode == 0, recovered.stderr
    metadata = load("xreview", ROOT / "bin/xreview").parse_receipt(recovered.stdout)
    assert metadata["models"]["codex"] == "gpt-6.1-sol"
    command = next(call for call in calls(env_all) if call["tool"] == "codex" and "-o" in call["args"])
    assert "you are codex (gpt-6.1-sol, medium)." in command["stdin"]


def test_interrupting_legacy_codex_probe_returns_a_failed_leg(tmp_path, monkeypatch):
    xr_module = load("xreview", ROOT / "bin/xreview")

    def interrupted(_):
        raise xr_module.ReviewInterrupted()

    monkeypatch.setattr(xr_module, "codex_version", interrupted)
    progress = xr_module.Progress("test", tmp_path / "progress", ["codex"])
    journal = xr_module.AttemptJournal(progress.path)
    budget = xr_module.ReviewerBudget(time.monotonic() + 10, 0)
    try:
        result = xr_module.execute_one_reviewer(
            "codex", xr_module.DEFAULTS["codex"][0], "medium", "prompt", tmp_path,
            10, progress, True, budget, journal, {"allow_legacy_codex": True},
        )
    finally:
        progress.f.close()
    assert result["status"] == "failed" and result["backend"] == "cli"
    assert result["body"] == "reviewer interrupted"


def test_native_timeout_waits_for_terminal_quota_result(env_all, native_review_spool):
    spool = native_review_spool
    args = native_review_args(spool) + ["--timeout", "1", "--pass-timeout", "12"]
    with start_review(env_all, args) as process:
        try:
            await_review_state(process, lambda: bool(spool.records()))
            request = spool.records()[0]
            request_id = request["id"]
            spool.claim(request_id)
            request = spool.record_task(request_id, {"taskId": "native-subscription-quota"})
            time.sleep(max(0, request["deadlineUnixMs"] / 1000 - time.time()) + 0.1)
            spool.submit(request_id, {"status": "failed", "body": "Quota limit", "quota": True})
            out, err = process.communicate(timeout=14)
            assert process.returncode == 0, err
        finally:
            if process.poll() is None:
                process.kill()
    receipt = load("xreview", ROOT / "bin/xreview").parse_receipt(out)
    assert receipt["same_family_reviewers"] == ["codex"] and receipt["failures"][0]["kind"] == "usage limit"


@pytest.mark.parametrize("restart", [True, False])
def test_slow_native_launch_keeps_the_full_reviewer_limit(tmp_path, monkeypatch, restart):
    xr_module = load("xreview", ROOT / "bin/xreview")
    native_module = load("xreview_native", ROOT / "bin/xreview_native.py")
    monkeypatch.setattr(xr_module, "NATIVE_SETTLEMENT_GRACE", 0.1)
    spool_dir = tmp_path / "spool"
    make_private_directory(spool_dir)
    spool = native_module.NativeSpool(spool_dir)
    # xreview reserves the spool before publishing, which creates its lock file. Two threads that
    # both create the lock file at once can fail on macOS.
    spool.reserve()
    if not restart:
        # Without reviewTimeoutMs the deadline stays where xreview first set it.
        publish = spool.publish
        monkeypatch.setattr(spool, "publish", lambda request: publish(
            {key: value for key, value in request.items() if key != "reviewTimeoutMs"}))
    progress = xr_module.Progress("test", tmp_path / "logs", ["claude"])
    journal = xr_module.AttemptJournal(progress.path)
    budget = xr_module.ReviewerBudget(time.monotonic() + 30, 0)
    attempt = xr_module.Attempt(journal, "claude", "claude-opus-5-5", "medium", {})
    limit = 4

    def controller():
        while not spool.records():
            time.sleep(0.025)
        request_id = spool.records()[0]["id"]
        # Each step lands after the previous deadline would have passed without a restart, with
        # 0.3 of the limit to spare on slow CI runners.
        time.sleep(0.4 * limit)
        spool.claim(request_id)
        time.sleep(0.7 * limit)
        spool.record_task(request_id, {"taskId": "slow-launch"})
        time.sleep(0.7 * limit)
        spool.submit(request_id, {"status": "completed", "body": GOOD.replace(r"\n", "\n"), "taskId": "slow-launch"})

    worker = threading.Thread(target=controller, daemon=True)
    worker.start()
    try:
        result = xr_module.run_native_attempt(
            spool, "claude", "claude-opus-5-5", "medium", "prompt", tmp_path, limit, progress, budget, attempt,
            {"snapshot_id": "test"},
        )
    finally:
        progress.f.close()
        # The controller keeps using the spool after a failed attempt returns.
        worker.join(timeout=15)
    assert result["status"] == ("completed" if restart else "failed"), result["body"]
    if not restart:
        assert "reviewer cap" in result["body"]


@pytest.mark.skipif(sys.platform == "win32", reason="exercises POSIX signals or process groups")
@pytest.mark.parametrize("explicit", [False, True])
def test_interrupting_auth_never_starts_a_reviewer(env_all, explicit):
    args = ["--author-family", "gemini"]
    if explicit:
        args += ["--reviewer", "claude"]
    process = start_review(env_all, args, FAKE_AUTH_SLEEP="30")
    try:
        await_review_state(process, lambda: sum(call["args"][0] in ("auth", "login") for call in calls(env_all))
                           == (1 if explicit else 2))
        process.send_signal(signal.SIGTERM)
        _, err = process.communicate(timeout=3)
        assert process.returncode == 143, err
        assert all(c["args"][0] in ("auth", "login", "--version") for c in calls(env_all))
        for call in calls(env_all):
            with pytest.raises(ProcessLookupError):
                os.kill(call["pid"], 0)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


@pytest.mark.skipif(sys.platform == "win32", reason="exercises POSIX signals or process groups")
def test_completed_leg_is_saved_before_interrupt_and_reused(env_all):
    process = start_review(env_all, ["--author-family", "gemini"], FAKE_SLEEP_CODEX="30")
    logs = env_all / ".xreview-logs"
    parse = load("xreview", ROOT / "bin/xreview").parse_receipt
    try:
        await_review_state(process, lambda: any(logs.glob("*-checkpoint-*.md")))
        checkpoint = next(logs.glob("*-checkpoint-*.md"))
        await_review_state(process, lambda: parse(checkpoint.read_text(encoding="utf-8")) is not None)
        assert parse(checkpoint.read_text(encoding="utf-8"))["completed_reviewers"] == ["claude"]
        process.send_signal(signal.SIGINT)
        out, err = process.communicate(timeout=3)
        assert process.returncode == 130, err
        assert parse(out)["completed_reviewers"] == ["claude"]
        assert not checkpoint.exists()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()

    receipt = env_all / "PLAN.review-1-claude+codex.md"
    r = xr("plan", str(env_all / "PLAN.md"), "--retry-failed", str(receipt), cwd=env_all)
    assert r.returncode == 0, r.stderr + r.stdout
    assert sum(c["tool"] == "claude" and "-p" in c["args"] for c in calls(env_all)) == 1


def test_structured_claude_errors_reach_the_report(env):
    r = xr("plan", str(plan(env)), cwd=env, extra_env={"FAKE_EXIT": "1", "FAKE_REVIEW": "credit check failed: API_ERR_42"})
    assert r.returncode == 2 and "API_ERR_42" in r.stdout


def test_plan_log_sits_next_to_the_plan_outside_a_repo(env):
    r = xr("plan", str(plan(env)), cwd=env)
    assert progress_log(r.stderr).parent.resolve() == (env / ".xreview-logs").resolve()


def test_repo_log_sits_inside_git_dir_and_keeps_checkout_clean(env):
    repo, g = make_repo(env)
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8"); g("checkout", "-qb", "f"); g("commit", "-qam", "c")
    r = xr("diff", "--base", "main", cwd=repo)
    assert r.returncode == 0, r.stderr
    log = progress_log(r.stderr)
    assert log.parent.resolve() == (repo / ".xreview-logs").resolve()
    assert g("status", "--porcelain") == ""
    g("checkout", "-qb", "f2")
    xr("diff", "--base", "main", cwd=repo)
    assert (repo / ".git/info/exclude").read_text(encoding="utf-8").count("xreview-*.log") == 1


def test_log_dir_override(env, tmp_path):
    r = xr("plan", str(plan(env)), cwd=env, extra_env={"XREVIEW_LOG_DIR": str(tmp_path / "logs")})
    assert progress_log(r.stderr).parent.resolve() == (tmp_path / "logs").resolve()


def test_log_dir_override_inside_a_repo_is_excluded_too(env):
    repo, g = make_repo(env)
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8"); g("checkout", "-qb", "f"); g("commit", "-qam", "c")
    r = xr("diff", "--base", "main", cwd=repo, extra_env={"XREVIEW_LOG_DIR": str(repo / "my-logs")})
    assert r.returncode == 0, r.stderr
    assert progress_log(r.stderr).parent.resolve() == (repo / "my-logs").resolve()
    assert g("status", "--porcelain") == ""


def test_non_utf8_exclude_file_is_handled(env):
    repo, g = make_repo(env)
    (repo / ".git/info").mkdir(exist_ok=True)
    (repo / ".git/info/exclude").write_bytes(b"caf\xe9\n")
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8"); g("checkout", "-qb", "f"); g("commit", "-qam", "c")
    r = xr("diff", "--base", "main", cwd=repo)
    assert r.returncode == 0, r.stderr
    assert progress_log(r.stderr).parent.resolve() == (repo / ".xreview-logs").resolve()
    assert (repo / ".git/info/exclude").read_bytes().startswith(b"caf\xe9\n")


@pytest.mark.parametrize("sub", ["logs[1]", ".", "a*b"])
def test_log_dir_override_with_odd_names_still_keeps_checkout_clean(env, sub):
    repo, g = make_repo(env)
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8"); g("checkout", "-qb", "f"); g("commit", "-qam", "c")
    (repo / "logs1").mkdir()
    (repo / "logs1" / "real.txt").write_text("must stay visible\n", encoding="utf-8")
    r = xr("diff", "--base", "main", cwd=repo, extra_env={"XREVIEW_LOG_DIR": str(repo / sub)})
    assert r.returncode == 0, r.stderr
    assert g("status", "--porcelain").strip() == "?? logs1/"


def test_failed_final_pr_lookup_is_not_a_clean_review(env):
    repo, g = make_repo(env)
    head = g("rev-parse", "HEAD").strip()
    f = env / "bin/gh"
    write_executable(f, f"""#!/usr/bin/env python3
import json, sys
a = sys.argv[1:]
if a[:2] == ["pr", "view"] and "-q" in a:
    sys.exit(1)
elif a[:2] == ["pr", "view"]:
    print(json.dumps({{"title": "T", "body": "B", "headRefOid": "{head}", "baseRefName": "main", "baseRefOid": "{head}", "url": "https://x/pr/7"}}))
elif a[:2] == ["pr", "diff"]:
    print("+x = 2")
""")
    r = xr("pr", "7", "--no-post", cwd=repo)
    assert r.returncode == 2 and "Couldn't confirm the PR head" in r.stdout
    assert progress_log(r.stderr).read_text(encoding="utf-8").rstrip().splitlines()[-1].split("] ", 1)[1].startswith("XREVIEW-END status=failed")


@pytest.mark.parametrize("stage,exit_code", [("view", 2), ("diff", 2), ("verify", 2), ("comment", 3)])
def test_pass_timeout_bounds_github_and_preserves_finished_reviews(env, stage, exit_code):
    repo, g = make_repo(env)
    fake_gh(env, head=g("rev-parse", "HEAD").strip())
    start = time.monotonic()
    budget = 12 if sys.platform == "win32" else 2
    r = xr("pr", "7", "--pass-timeout", str(budget), cwd=repo, extra_env={"FAKE_GH_STALL": stage})
    assert r.returncode == exit_code, r.stderr + r.stdout
    assert time.monotonic() - start < budget + 3
    assert "timed out" in r.stderr + r.stdout and "Traceback" not in r.stderr
    if stage in ("verify", "comment"):
        receipt = next((repo / ".xreview-logs").glob("xreview-pr7*.md"))
        meta = load("xreview", ROOT / "bin/xreview").parse_receipt(receipt.read_text(encoding="utf-8"))
        assert meta["completed_reviewers"] == ["claude"]
        if stage == "verify":
            assert "saved checkpoint" in r.stderr
            assert meta["validation_pending"]
            count = len(calls(env))
            recovered = xr("pr", "7", "--retry-failed", str(receipt), "--no-post", cwd=repo,
                           extra_env={"T3CODE_THREAD_ID": "test"})
            assert recovered.returncode == 0, recovered.stderr + recovered.stdout
            assert recovered.stdout.count("# Cross-review") == 1
            assert "This review failed" not in recovered.stdout
            assert len(calls(env)) == count


def test_comment_failure_report_is_private(env):
    repo, g = make_repo(env)
    head = g("rev-parse", "HEAD").strip()
    fake_gh(env, head=head, comment_exit=1)
    r = xr("pr", "7", cwd=repo)
    saved = Path(r.stderr.split("report saved to ")[1].strip())
    assert_private_file(saved)
    assert saved.parent.resolve() == progress_log(r.stderr).parent.resolve()
    assert g("status", "--porcelain") == ""  # the saved report does not make the checkout unclean


# ---- 3-choose-2 parallel xreview, agy/grok, sanitized snapshots & flock cycles ----

def test_three_choose_two_parallel_routing_and_isolated_followup(env_all):
    p = env_all / "PLAN.md"
    p.write_text("# Plan\nStep 1\n", encoding="utf-8")
    r = xr(
        "plan",
        str(p),
        "--author-family",
        "claude",
        "--brief",
        "ship parallel xreview",
        cwd=env_all,
        extra_env={
            "OPENAI_API_KEY": "secret",
            "GEMINI_API_KEY": "secret",
            "FAKE_REVIEW_CODEX": "## Important\\n1. CODEX-ONLY-BUG\\n## Suggestions\\nNone.\\n## Nits\\nNone.",
            "FAKE_REVIEW_AGY": "## Important\\n1. GEMINI-ONLY-BUG\\n## Suggestions\\nNone.\\n## Nits\\nNone.",
        },
    )
    assert r.returncode == 0, r.stderr + r.stdout
    saved = env_all / "PLAN.review-1-codex+agy.md"
    assert saved.is_file()
    report = saved.read_text(encoding="utf-8")
    assert "CODEX-ONLY-BUG" in report and "GEMINI-ONLY-BUG" in report
    assert "gpt-6.2-sol, medium" in report and "gemini-4-hydrogen-high, high" in report

    # Duplicate Pass 1 without --previous is blocked.
    dup = xr("plan", str(p), "--author-family", "claude", "--brief", "ship parallel xreview", cwd=env_all)
    assert dup.returncode == 1 and "Pass-1 review already completed" in dup.stderr

    # Pass 2 (--previous) sends each reviewer ONLY its own Pass-1 section with its Pass-1 model.
    p.write_text("# Plan\nStep 1 fixed\n", encoding="utf-8")
    r2 = xr("plan", str(p), "--author-family", "claude", "--brief", "ship parallel xreview", "--previous", str(saved), cwd=env_all)
    assert r2.returncode == 0, r2.stderr + r2.stdout
    all_calls = calls(env_all)
    codex_followup = [c for c in all_calls if c["tool"] == "codex" and "-o" in c["args"]][-1]
    agy_followup = [c for c in all_calls if c["tool"] == "agy" and "-p" in c["args"]][-1]
    assert "CODEX-ONLY-BUG" in codex_followup["stdin"] and "GEMINI-ONLY-BUG" not in codex_followup["stdin"]
    assert "GEMINI-ONLY-BUG" in agy_followup["stdin"] and "CODEX-ONLY-BUG" not in agy_followup["stdin"]
    assert "gemini-4-hydrogen-high" in agy_followup["args"]
    assert codex_followup["env"] == ["XREVIEW_CHILD"] and agy_followup["env"] == ["XREVIEW_CHILD"]

    # Pass 3 is hard-blocked.
    p.write_text("# Plan\nStep 1 third edit\n", encoding="utf-8")
    r3 = xr("plan", str(p), "--author-family", "claude", "--brief", "ship parallel xreview", "--previous", str(saved), cwd=env_all)
    assert r3.returncode == 1 and "2-pass review limit is reached" in r3.stderr


def test_antigravity_effort_override_uses_hydrogen_variant(env_all):
    r = xr(
        "plan", str(plan(env_all)), "--author-family", "codex", "--reviewer", "agy", cwd=env_all,
        extra_env={"XREVIEW_EFFORT_AGY": "xhigh"},
    )
    assert r.returncode == 0, r.stderr + r.stdout
    agy = next(c for c in calls(env_all) if c["tool"] == "agy" and "-p" in c["args"])
    assert agy["args"][agy["args"].index("--model") + 1] == "gemini-4-hydrogen-xhigh"


@pytest.mark.parametrize("model, effort", [
    ("gemini-4-neon-medium", "medium"), ("gemini-4-neon-xhigh", "xhigh"),
    ("gemini-4-neon-max", "max"), ("claude-opus-5-5-high", "high"),
])
def test_antigravity_model_suffix_selects_effort(env_all, model, effort):
    r = xr(
        "plan", str(plan(env_all)), "--author-family", "codex", "--reviewer", "agy", cwd=env_all,
        extra_env={"XREVIEW_MODEL_AGY": model, "XREVIEW_EFFORT_AGY": "low"},
    )
    assert r.returncode == 0, r.stderr + r.stdout
    agy = next(c for c in calls(env_all) if c["tool"] == "agy" and "-p" in c["args"])
    assert agy["args"][agy["args"].index("--model") + 1] == model
    assert load("xreview", ROOT / "bin/xreview").parse_receipt(r.stdout)["efforts"]["agy"] == effort


def test_sanitized_snapshot_ignores_export_ignore_strips_hooks_and_renames_instruction_files(env_all):
    repo, g = make_repo(env_all)
    (repo / ".gitattributes").write_text("kept_under_export_ignore.py export-ignore\n", encoding="utf-8")
    (repo / "kept_under_export_ignore.py").write_text("VALUE = 42\n", encoding="utf-8")
    (repo / ".agents").mkdir()
    (repo / ".agents/hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    (repo / ".Claude").mkdir()
    (repo / ".Claude/settings.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    (repo / "AGENTS.md").write_text("# Repo instructions\n", encoding="utf-8")
    (repo / "AGENTS.override.md").write_text("# Override instructions\n", encoding="utf-8")
    (repo / "CLAUDE.md").write_text("# Legacy instructions\n", encoding="utf-8")
    renamed = [".mcp.json", "mcp.json", ".claude.json", "opencode.jsonc",
               ".cursorrules", ".windsurfrules", ".github/copilot-instructions.md"]
    stripped = [".opencode/settings.json"]
    for name in renamed + stripped:
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("test data", encoding="utf-8")
    g("add", ".")
    g("commit", "-qm", "add snapshot test files")
    g("checkout", "-qb", "feature")
    (repo / "a.py").write_text("x = 99\n", encoding="utf-8")
    g("commit", "-qam", "edit a")

    r = xr("diff", "--base", "main", "--author-family", "gemini", "--reviewer", "claude", cwd=repo)
    assert r.returncode == 0, r.stderr + r.stdout
    review_call = [c for c in calls(env_all) if c["tool"] == "claude" and "-p" in c["args"]][0]
    files = set(review_call["cwd_files"])
    assert "kept_under_export_ignore.py" in files
    assert "AGENTS.md.reviewed-data" in files and "AGENTS.md" not in files
    assert "AGENTS.override.md.reviewed-data" in files and "AGENTS.override.md" not in files
    assert "CLAUDE.md.reviewed-data" in files and "CLAUDE.md" not in files
    assert set(renamed + stripped).isdisjoint(files)
    assert {name + ".reviewed-data" for name in renamed} <= files
    assert not any(Path(f).parts[0].lower() in (".git", ".agents", ".claude") for f in files)
    assert review_call["cwd_writable"] is False


def test_log_coalesces_thoughts_and_times_a_replacement(env_all):
    r = xr("plan", str(plan(env_all)), "--author-family", "codex", cwd=env_all,
           extra_env={"FAKE_EXIT_CLAUDE": "1", "FAKE_THOUGHTS": "20"})
    assert r.returncode == 0, r.stderr + r.stdout
    assert progress_log(r.stderr).read_text(encoding="utf-8").count("[agy] thinking") == 1
    times = load("xreview", ROOT / "bin/xreview").parse_receipt(r.stdout)["stage_seconds"]["codex"]
    assert times["signing in"] == 0 <= times["reviewing"] <= times["finished"]


def test_followup_keeps_completed_named_reviewers_without_shell_overrides(env_all):
    proposal = plan(env_all)
    first = xr("plan", str(proposal), "--author-family", "codex", cwd=env_all,
               extra_env={"XREVIEW_MODEL_CLAUDE": "claude-fable-5-2", "XREVIEW_MODEL_AGY": "gemini-4-neon-medium"})
    assert first.returncode == 0, first.stderr
    receipt = next(env_all.glob("*.review-1-*.md"))
    proposal.write_text("# Updated plan", encoding="utf-8")
    second = xr("plan", str(proposal), "--previous", str(receipt), cwd=env_all,
                extra_env={"XREVIEW_EFFORT_AGY": "low"})
    assert second.returncode == 0, second.stderr
    assert "claude-fable-5-2" in second.stdout
    assert "gemini-4-neon-medium, medium" in second.stdout


def next_step(stderr):
    return stderr[stderr.index("XREVIEW-NEXT "):]


def run_retry(command, *, cwd, extra_env=None):
    if sys.platform != "win32":
        return xr(*shlex.split(command)[1:], cwd=cwd, extra_env=extra_env)
    import base64
    import tempfile

    real_xreview = str((ROOT / "bin/xreview").resolve())
    powershell = str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe")
    with tempfile.TemporaryDirectory() as temp:
        wrapper = Path(temp) / "xreview_fake_bootstrap.py"
        wrapper.write_text(
            "import os, runpy, sys\n"
            f"sys.argv[0] = {real_xreview!r}\n"
            'main = runpy.run_path(sys.argv[0])["main"]\n'
            'child_env_for = main.__globals__["child_env_for"]\n'
            'main.__globals__["child_env_for"] = lambda reviewer: {\n'
            "    **child_env_for(reviewer),\n"
            '    **{k: v for k, v in os.environ.items() if k.startswith("FAKE_")},\n'
            "}\n"
            "sys.exit(main())\n",
            encoding="utf-8",
        )
        old_token = subprocess.list2cmdline([real_xreview]).replace("'", "''")
        new_token = subprocess.list2cmdline([str(wrapper)]).replace("'", "''")
        assert old_token in command, command
        rewritten = command.replace(old_token, new_token)
        script = f"{rewritten}\nexit $LASTEXITCODE\n"
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        return subprocess.run(
            [powershell, "-NoProfile", "-EncodedCommand", encoded],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, **(extra_env or {})},
            timeout=30,
        )


def test_stale_pr_followup_prints_a_command_that_is_accepted(env):
    repo, g = make_repo(env)
    head = g("rev-parse", "HEAD").strip()
    fake_gh(env, head=head)
    first = xr("pr", "7", "--no-post", cwd=repo)
    assert first.returncode == 0, first.stderr
    receipt = next((repo / ".xreview-logs").glob("xreview-pr7*.md"))
    base = head
    (repo / "a.py").write_text("x = 9\n", encoding="utf-8"); g("commit", "-qam", "fix")
    head = g("rev-parse", "HEAD").strip()
    fake_gh(env, head=head, base=base, moved_base_name="release")
    stale = xr("pr", "7", "--no-post", "--previous", str(receipt), cwd=repo)
    assert stale.returncode == 2 and "Stale" in stale.stdout
    fake_gh(env, head=head, base=base, base_name="release")
    again = run_retry(next_step(stale.stderr).splitlines()[1], cwd=repo)
    assert again.returncode == 0, again.stderr


def test_unverified_pr_prints_a_retry_command_until_attempts_run_out(env):
    repo, g = make_repo(env)
    fake_gh(env, head=g("rev-parse", "HEAD").strip())
    budget = "12" if sys.platform == "win32" else "4"
    stall = {"FAKE_GH_STALL": "verify"}
    r = xr("pr", "7", "--no-post", "--pass-timeout", budget, cwd=repo, extra_env=stall)
    for _ in range(2):
        assert r.returncode == 2 and "timed out" in r.stdout
        r = run_retry(next_step(r.stderr).splitlines()[1], cwd=repo, extra_env=stall)
    assert next_step(r.stderr).startswith("XREVIEW-NEXT blocked. PR verification still fails after 3 runs")


def test_unverified_pr_retry_command_finishes_the_review(env):
    repo, g = make_repo(env)
    fake_gh(env, head=g("rev-parse", "HEAD").strip())
    budget = "12" if sys.platform == "win32" else "4"
    r = xr("pr", "7", "--no-post", "--pass-timeout", budget, cwd=repo, extra_env={"FAKE_GH_STALL": "verify"})
    assert r.returncode == 2
    again = run_retry(next_step(r.stderr).splitlines()[1], cwd=repo)
    assert again.returncode == 0, again.stderr


def test_followup_validation_only_retry_does_not_rebuild_the_delta(env, monkeypatch, capsys):
    repo, g = make_repo(env)
    g("checkout", "-qb", "feature")
    (repo / "a.py").write_text("x = 2\n")
    g("commit", "-qam", "pass one")
    fake_gh(env, head=g("rev-parse", "HEAD").strip())
    first = xr("pr", "7", "--no-post", cwd=repo)
    assert first.returncode == 0, first.stderr

    (repo / "a.py").write_text("x = 3\n")
    g("commit", "-qam", "follow-up")
    fake_gh(env, head=g("rev-parse", "HEAD").strip())
    budget = "12" if sys.platform == "win32" else "4"
    attempt = xr("pr", "7", "--no-post", "--pass-timeout", budget, "--previous", str(saved_receipt(first)),
                 cwd=repo, extra_env={"FAKE_GH_STALL": "verify"})
    assert attempt.returncode == 2, attempt.stderr
    module = load_xreview_with_fake_env(monkeypatch)
    assert module.parse_receipt(attempt.stdout)["validation_pending"]
    reviewer_count = len(calls(env))

    def diff_is_unavailable(*args, **kwargs):
        return None, "the older comparison is unavailable"

    monkeypatch.chdir(repo)
    monkeypatch.setattr(module, "changes_since", diff_is_unavailable)
    monkeypatch.setattr(module, "changed_file_diffs", diff_is_unavailable)
    result = module.main(["pr", "7", "--no-post", "--retry-failed", str(saved_receipt(attempt))])
    assert result == 0, capsys.readouterr().err
    assert len(calls(env)) == reviewer_count


def test_policy_change_after_pass1_prints_a_command_that_is_accepted(env_all):
    repo, g = make_repo(env_all)
    base = g("rev-parse", "HEAD").strip()
    g("checkout", "-qb", "new-base")
    (repo / ".xreview-config.json").write_text('{"exclude_vendors": ["claude"]}', encoding="utf-8")
    g("add", "."); g("commit", "-qm", "new base")
    moved = g("rev-parse", "HEAD").strip()
    g("checkout", "-q", "main")
    fake_gh(env_all, head=base, moved_base=moved)
    r = xr("pr", "7", "--no-post", "--author-family", "codex", cwd=repo)
    assert r.returncode == 2 and "excludes claude" in r.stdout
    fake_gh(env_all, head=base, base=moved)
    again = run_retry(next_step(r.stderr).splitlines()[1], cwd=repo)
    assert again.returncode == 0, again.stderr
    receipt = load("xreview", ROOT / "bin/xreview").parse_receipt(again.stdout)
    assert set(receipt["completed_reviewers"]) == {"codex", "agy"}
    assert len([c for c in calls(env_all) if c["tool"] == "agy" and "-p" in c["args"]]) == 1


def test_retry_command_preserves_brief_quotes_and_metacharacters(env_all, monkeypatch, capsys):
    p = plan(env_all)
    brief = 'don\u2019t say "hi" & keep \'single\' \\"slashes\\" $env:PATH'
    monkeypatch.chdir(env_all)
    module = load_xreview_with_fake_env(monkeypatch)
    monkeypatch.setattr(module.ReviewerBudget, "claim_fallback", lambda self: False)
    monkeypatch.setenv("FAKE_EXIT_CODEX", "1")
    assert module.main(["plan", str(p), "--author-family", "gemini", "--brief", brief]) == 2
    step = next_step(capsys.readouterr().err)
    assert step.startswith("XREVIEW-NEXT retry now")
    command = step.splitlines()[1]
    monkeypatch.delenv("FAKE_EXIT_CODEX")
    again = run_retry(command, cwd=env_all)
    assert again.returncode == 0, again.stderr
    assert f"- **Brief:** {brief}" in again.stdout
    prompts = [c["stdin"] or c["prompt_file"] for c in calls(env_all) if c["stdin"] or c["prompt_file"]]
    assert any(brief in text for text in prompts)


def test_windows_rerun_command_uses_process_start_info_for_quotes_and_native_spool(tmp_path, monkeypatch):
    from types import SimpleNamespace
    module = load("xreview", ROOT / "bin/xreview")
    assert module.ps_string("") == "''"
    assert module.ps_string("\u2019foo") == "('' + [char]0x2019 + 'foo')"
    assert module.ps_string("plain") == "'plain'"
    monkeypatch.setattr(module.platform, "WINDOWS", True)
    args = SimpleNamespace(
        mode="plan", target="plan.md", base=None, pr_head=None, pr_patch_sha256=None,
        given_brief='don\u2019t say "hi" & keep \'single\'', cli_fallback=None, reviewer=None,
        followup_reviewer=None, model=None, timeout=420, pass_timeout=1800, no_post=False,
    )
    command = module.rerun_command(args, "codex", retry="r.md", native=["claude", "agy"], temp_spool=True)
    assert "[Diagnostics.ProcessStartInfo]::new()" in command
    assert "$c.StandardOutputEncoding = [Text.UTF8Encoding]::new($false);" in command
    assert "$global:LASTEXITCODE = $p.ExitCode" in command
    assert "native-create --temp" in command
    assert "--native-spool" in command and "--native-reviewer claude --native-reviewer agy" in command
    assert r'\"hi\"' in command and "''single''" in command and "[char]0x2019" in command

    curly_dir = tmp_path / "O\u2019Neil"
    curly_dir.mkdir()
    monkeypatch.chdir(curly_dir)
    monkeypatch.setenv("XREVIEW_LOG_DIR", str(curly_dir / "logs"))
    if sys.platform != "win32":
        monkeypatch.setattr(module.platform, "executable_words", lambda words: ["/usr/bin/git", *words[1:]], raising=False)
    monkeypatch.setattr(module.platform, "user_identity", lambda: "S-1-5-21-test", raising=False)
    monkeypatch.setattr(module, "current_branch", lambda *, exact: "feat/O\u2019Neil")
    diff_args = SimpleNamespace(mode="diff", target=None, merge_base="main", previous=None, retry_failed=None)
    reset = module.reset_command(diff_args, "primary", tmp_path / "cycles", base="main")
    assert "Set-Location -LiteralPath (" in reset and "[char]0x2019" in reset
    assert "$env:XREVIEW_LOG_DIR =" not in reset
    assert "$s.EnvironmentVariables['XREVIEW_LOG_DIR'] =" in reset
    assert "$s.StandardOutputEncoding = [Text.UTF8Encoding]::new($false);" in reset
    assert reset.count("$s.WorkingDirectory = ") == 2
    assert "[string]::Equals($ref, ('feat/O' + [char]0x2019 + 'Neil'), [StringComparison]::Ordinal)" in reset


def test_windows_diff_reset_reads_unicode_ref_from_target_checkout(tmp_path, monkeypatch):
    import base64
    import shutil
    from types import SimpleNamespace

    if sys.platform == "win32":
        powershell = str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe")
    else:
        powershell = shutil.which("pwsh")
    if not powershell:
        pytest.skip("PowerShell is unavailable")

    module = load("xreview", ROOT / "bin/xreview")
    repo = tmp_path / "O\u2019Neil"
    repo.mkdir()
    branch = "feat/O\u2019Neil\u00a0"
    subprocess.run(["git", "init", "-q", "--template="], cwd=repo, check=True)
    subprocess.run(["git", "symbolic-ref", "HEAD", f"refs/heads/{branch}"], cwd=repo, check=True)

    monkeypatch.chdir(repo)
    current_branch = module.current_branch(exact=True)
    assert current_branch == branch
    assert module.current_branch() == branch.rstrip()
    monkeypatch.setattr(module, "current_branch", lambda *, exact: current_branch)
    monkeypatch.setattr(module.platform, "WINDOWS", True)
    monkeypatch.setattr(module.platform, "user_identity", lambda: "S-1-5-21-test", raising=False)
    if sys.platform != "win32":
        git = shutil.which("git")
        monkeypatch.setattr(module.platform, "executable_words", lambda words: [git, *words[1:]], raising=False)
    real_invoke = module.ps_invoke

    def invoke_with_probe(words, **kwargs):
        if words[0] == "xreview":
            words = [sys.executable, "-c", "import pathlib; print(ascii(pathlib.Path.cwd().name))"]
        return real_invoke(words, **kwargs)

    monkeypatch.setattr(module, "ps_invoke", invoke_with_probe)
    args = SimpleNamespace(mode="diff", target=None, merge_base="main", previous=None, retry_failed=None)
    command = module.reset_command(args, "primary", tmp_path / "cycles", base="main")
    command = command.removeprefix("XREVIEW-RESET-COMMAND: ")
    script = f"[Console]::OutputEncoding = [Text.Encoding]::ASCII; {command}\nexit $LASTEXITCODE"
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    argv = [powershell, "-NoProfile", "-EncodedCommand", encoded]
    result = subprocess.run(
        argv, cwd=tmp_path, capture_output=True, encoding="utf-8", errors="replace", timeout=30
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ascii(repo.name)

    subprocess.run(["git", "symbolic-ref", "HEAD", "refs/heads/another"], cwd=repo, check=True)
    refused = subprocess.run(
        argv, cwd=tmp_path, capture_output=True, encoding="utf-8", errors="replace", timeout=30
    )
    assert refused.returncode != 0
    assert refused.stdout.strip() == ""
    assert "checkout no longer matches the review cycle" in refused.stderr


@pytest.mark.skipif(sys.platform != "win32", reason="executes Windows PowerShell 5.1 command quoting")
def test_windows_native_rerun_and_reset_commands_execute_in_powershell(tmp_path, monkeypatch):
    import base64
    from types import SimpleNamespace

    module = load("xreview", ROOT / "bin/xreview")
    powershell = str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe")

    # Exercise UTF-8 spool capture under a Unicode temp path and curly-quote brief delivery.
    unicode_tmp = tmp_path / "Jos\u00e9 \u6e2c"
    unicode_tmp.mkdir()
    brief = '\u2019lead don\u2019t say "hi" & keep \'single\''
    args = SimpleNamespace(
        mode="plan", target=str(tmp_path / "PLAN.md"), base=None, pr_head=None, pr_patch_sha256=None,
        given_brief=brief, cli_fallback=None, reviewer=None, followup_reviewer=None, model=None,
        timeout=420, pass_timeout=1800, no_post=False,
    )
    command = module.rerun_command(args, "codex", retry="r.md", native=["claude", "agy"], temp_spool=True)
    probe = tmp_path / "probe_argv.py"
    probe.write_text("import json, sys\nprint(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
    real_xreview = str((ROOT / "bin/xreview").resolve())
    old_token = subprocess.list2cmdline([real_xreview]).replace("'", "''")
    new_token = subprocess.list2cmdline([str(probe)]).replace("'", "''")
    head, sep, tail = command.rpartition(old_token)
    assert sep, command
    rewritten = head + new_token + tail
    script = f"{rewritten}\nexit $LASTEXITCODE\n"
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    env = {**os.environ, "TMP": str(unicode_tmp), "TEMP": str(unicode_tmp)}
    res = subprocess.run(
        [powershell, "-NoProfile", "-EncodedCommand", encoded],
        cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=30,
    )
    assert res.returncode == 0, res.stderr + res.stdout
    lines = [line for line in res.stdout.splitlines() if line.strip()]
    argv = json.loads(lines[-1])
    spool_path = Path(argv[argv.index("--native-spool") + 1])
    assert spool_path.is_dir() and "Jos\u00e9 \u6e2c" in str(spool_path)
    assert argv[argv.index("--brief") + 1] == brief

    # Exercise curly apostrophe in Set-Location and leading special character in ps_string.
    curly_dir = tmp_path / "O\u2019Neil"
    curly_dir.mkdir()
    lead = "\u2019lead"
    check_script = (
        f"Set-Location -LiteralPath {module.ps_string(str(curly_dir))} -ErrorAction Stop; "
        f"$v = {module.ps_string(lead)}; "
        "if ((Get-Location).Path -ne $v -and (Get-Location).Path.EndsWith('Neil') -and $v.Length -eq 5) { exit 0 } else { exit 2 }"
    )
    res2 = subprocess.run(
        [powershell, "-NoProfile", "-EncodedCommand", base64.b64encode(check_script.encode("utf-16-le")).decode("ascii")],
        cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    assert res2.returncode == 0, res2.stderr + res2.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="executes the emitted POSIX shell command")
@pytest.mark.parametrize("temp_spool, create", [(False, "xreview native-create"), (True, "xreview native-create --temp")])
def test_native_retry_command_creates_a_matching_spool(temp_spool, create):
    from types import SimpleNamespace
    args = SimpleNamespace(mode="pr", target="7", base=None, pr_head="a" * 40, pr_patch_sha256=None, given_brief="b",
                           cli_fallback=None, reviewer=None, followup_reviewer="codex", model="m", timeout=420, pass_timeout=1800,
                           no_post=False)
    command = load("xreview", ROOT / "bin/xreview").rerun_command(
        args, "claude", retry="r.md", native=["codex", "agy"], temp_spool=temp_spool)
    assert command.startswith(f'SPOOL="$({create})" && ') and "--pr-head" not in command
    assert "--model" not in command and "--followup-reviewer" not in command
    followup = load("xreview", ROOT / "bin/xreview").rerun_command(args, "claude", previous="p.md")
    assert followup.endswith("--previous p.md --followup-reviewer codex --model m")
    args.reviewer = "claude"
    assert "--reviewer claude" in load("xreview", ROOT / "bin/xreview").rerun_command(args, "codex", previous="p.md")
    args.reviewer = None
    assert load("xreview", ROOT / "bin/xreview").rerun_command(args, "claude").endswith("--brief b")
    assert command.endswith('--native-spool "$SPOOL" --native-reviewer codex --native-reviewer agy')


def test_completed_review_prints_no_next_step(env_all):
    r = xr("plan", str(plan(env_all)), "--author-family", "gemini", cwd=env_all)
    assert r.returncode == 0 and "XREVIEW-NEXT" not in r.stderr


def test_retry_requires_the_current_receipt(env_all):
    p = plan(env_all)
    args = ["plan", str(p), "--author-family", "gemini"]
    broken = {"FAKE_EXIT": "1"}
    first = xr(*args, cwd=env_all, extra_env=broken)
    old = saved_receipt(first)
    second = xr(*args, "--retry-failed", str(old), cwd=env_all, extra_env=broken)
    latest = saved_receipt(second)
    assert first.returncode == second.returncode == 2 and old != latest
    count = len(calls(env_all))
    rejected = xr(*args, "--retry-failed", str(old), cwd=env_all)
    assert rejected.returncode == 1 and f"--retry-failed {latest}" in rejected.stderr
    assert len(calls(env_all)) == count
    completed = xr(*args, "--retry-failed", str(latest), cwd=env_all)
    assert completed.returncode == 0, completed.stderr + completed.stdout
    assert load("xreview", ROOT / "bin/xreview").parse_receipt(completed.stdout)["completed_reviewers"] == ["claude", "codex"]


def test_trusted_base_xreview_config_excludes_vendor(env_all):
    repo, g = make_repo(env_all)
    (repo / ".xreview-config.json").write_text('{"exclude_vendors": ["agy"]}\n', encoding="utf-8")
    g("add", ".xreview-config.json")
    g("commit", "-qm", "policy on main")
    g("checkout", "-qb", "feature")
    # Untrusted branch tries to re-enable all vendors; base branch policy still wins!
    (repo / ".xreview-config.json").write_text('{"exclude_vendors": []}\n', encoding="utf-8")
    (repo / "a.py").write_text("x = 7\n", encoding="utf-8")
    g("commit", "-qam", "feature edit")

    r = xr("diff", "--base", "main", "--author-family", "claude", cwd=repo)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "**Reviewer:** codex" in r.stdout and "agy" not in r.stdout

    # A policy file added ONLY on the feature branch (absent on main) is ignored!
    repo2 = env_all / "repo2"
    repo2.mkdir()
    g2 = lambda *a: subprocess.run(["git", "-C", str(repo2), *a], check=True, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    g2("init", "-q", "-b", "main"); g2("config", "user.email", "t@t"); g2("config", "user.name", "t")
    (repo2 / "a.py").write_text("x = 1\n", encoding="utf-8"); g2("add", "."); g2("commit", "-qm", "base")
    g2("checkout", "-qb", "untrusted-pr")
    (repo2 / ".xreview-config.json").write_text('{"exclude_vendors": ["agy"]}\n', encoding="utf-8")
    (repo2 / "a.py").write_text("x = 2\n", encoding="utf-8")
    g2("add", "."); g2("commit", "-qm", "try to suppress agy")
    r2 = xr("diff", "--base", "main", "--author-family", "claude", cwd=repo2)
    assert r2.returncode == 0, r2.stderr + r2.stdout
    assert "codex" in r2.stdout and "agy" in r2.stdout


def test_retry_failed_works_on_failed_followup_pass(env_all):
    p = env_all / "FOLLOWUP_RETRY.md"
    p.write_text("# Plan\nInitial\n", encoding="utf-8")
    r1 = xr("plan", str(p), "--author-family", "gemini", cwd=env_all)
    assert r1.returncode == 0
    pass1_file = env_all / "FOLLOWUP_RETRY.review-1-claude+codex.md"

    p.write_text("# Plan\nEdited for pass 2\n", encoding="utf-8")
    r2_fail = xr(
        "plan",
        str(p),
        "--author-family",
        "gemini",
        "--previous",
        str(pass1_file),
        cwd=env_all,
        extra_env={"FAKE_EXIT": "1"},
    )
    assert r2_fail.returncode == 2
    failed_followup = saved_receipt(r2_fail)

    r2_retry = xr("plan", str(p), "--retry-failed", str(failed_followup), cwd=env_all)
    assert r2_retry.returncode == 0, r2_retry.stderr + r2_retry.stdout
    assert "# Cross-review (follow-up): completed" in r2_retry.stdout


def test_moving_base_does_not_reset_cycle_and_url_pr_receipt_saves_cleanly(env_all):
    repo, g = make_repo(env_all)
    g("update-ref", "refs/remotes/origin/main", "main")
    g("checkout", "-qb", "claude/sub/feature")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    g("commit", "-qam", "first feature commit")

    r1 = xr("diff", "--base", "origin/main", "--author-family", "gemini", cwd=repo)
    assert r1.returncode == 0, r1.stderr
    receipt1 = Path(r1.stderr.split("saved receipt ")[1].splitlines()[0].strip())
    assert receipt1.is_file()
    assert receipt1.name.startswith("xreview-diff-") and "diffitem" not in receipt1.name
    assert "+codex.log" in progress_log(r1.stderr).name

    # Advance main & origin/main (changing base_sha while merge-base stays fixed):
    # duplicate Pass 1 under any equivalent ref spelling must still be blocked!
    g("checkout", "-q", "main")
    (repo / "other.py").write_text("y = 1\n", encoding="utf-8")
    g("add", "other.py")
    g("commit", "-qm", "advance main")
    g("update-ref", "refs/remotes/origin/main", "main")
    g("checkout", "-q", "claude/sub/feature")

    for ref_spelling in ("main", "origin/main", "refs/remotes/origin/main", "main~0"):
        dup = xr("diff", "--base", ref_spelling, "--author-family", "gemini", cwd=repo)
        assert dup.returncode == 1 and "Pass-1 review already completed" in dup.stderr

    # Reusing the same branch name later off the new main tip gets a new merge-base and is NOT permanently bricked!
    g("checkout", "-q", "main")
    g("branch", "-D", "claude/sub/feature")
    g("checkout", "-qb", "claude/sub/feature")
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8")
    g("commit", "-qam", "fresh work on reused branch name")
    fresh = xr("diff", "--base", "main", "--author-family", "gemini", cwd=repo)
    assert fresh.returncode == 0, fresh.stderr

    for copy in (repo / ".xreview-logs").glob("*.public.md"):
        copy.unlink()  # this PR pass is about receipts, not about posting the diff pass

    # PR review passed as a full URL saves its receipt cleanly, separates fork PRs, and matches numeric key.
    g("update-ref", "refs/remotes/origin/release/1.0", "main")
    head = g("rev-parse", "HEAD").strip()
    base = g("rev-parse", "main").strip()
    gh_bin = env_all / "bin/gh"
    write_executable(gh_bin, f"""#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
if os.environ.get("FAKE_GH_FAIL") == "1":
    sys.stderr.write("gh: offline\\n")
    sys.exit(1)
target = a[2] if len(a) > 2 else ""
if a[:2] == ["pr", "view"] and "-q" in a:
    print(json.dumps({{"headRefOid": "{head}", "baseRefName": "release/1.0", "baseRefOid": "{base}"}}))
elif a[:2] == ["pr", "view"]:
    url = target if target.startswith("http") else f"https://github.com/o/r/pull/{{target}}"
    num = int(url.rstrip("/").split("/")[-1])
    print(json.dumps({{"number": num, "title": "T", "body": "B", "headRefOid": "{head}", "baseRefName": "release/1.0", "baseRefOid": "{base}", "url": url}}))
elif a[:2] == ["pr", "diff"]:
    print("+x = 3")
""")

    pr_run = xr("pr", "https://github.com/o/r/pull/42", "--no-post", "--author-family", "gemini", cwd=repo)
    assert pr_run.returncode == 0, pr_run.stderr
    pr_receipt = Path(pr_run.stderr.split("saved receipt ")[1].splitlines()[0].strip())
    assert pr_receipt.is_file() and "pr42" in pr_receipt.name

    mod = load("xr_key_mod", ROOT / "bin/xreview")
    import argparse as _ap
    cycles_dir = repo / ".git/info/xreview-cycles"
    a_num = _ap.Namespace(mode="pr", target="42", reviewer=None, retry_failed=None, previous=None, base=None)
    num_key = mod.compute_cycle_key(a_num, repo, cycles_dir=cycles_dir)[0]
    assert (cycles_dir / f"{num_key}.json").is_file()

    # Fork PR #42 on another repo has its own canonical URL and does NOT collide!
    a_fork = _ap.Namespace(mode="pr", target="https://github.com/fork/r/pull/42", reviewer=None, retry_failed=None, previous=None, base=None)
    fork_key = mod.compute_cycle_key(a_fork, repo, cycles_dir=cycles_dir)[0]
    assert fork_key != num_key

    # Failing gh fails closed instead of guessing main!
    os.environ["FAKE_GH_FAIL"] = "1"
    try:
        with pytest.raises(SystemExit) as exc:
            mod.compute_cycle_key(a_num, repo, cycles_dir=cycles_dir)
        assert exc.value.code == 1
    finally:
        os.environ.pop("FAKE_GH_FAIL", None)


def test_followup_failed_snapshot_change_recovery_and_phase_validation(env_all):
    p = env_all / "RECOVERY.md"
    p.write_text("# Plan\nInitial\n", encoding="utf-8")
    # First trigger a Pass-1 failure so we also have an old failed Pass-1 receipt on S1.
    p1_fail = xr(
        "plan",
        str(p),
        "--author-family",
        "gemini",
        cwd=env_all,
        extra_env={"FAKE_EXIT": "1"},
    )
    assert p1_fail.returncode == 2
    failed_p1_file = saved_receipt(p1_fail)

    # --previous MUST reject a failed Pass-1 receipt (both partial failure and 0-completed failure)!
    bad_prev = xr("plan", str(p), "--author-family", "gemini", "--previous", str(failed_p1_file), cwd=env_all)
    assert bad_prev.returncode == 1 and "failed" in bad_prev.stderr

    # Conflicting --reviewer on --retry-failed of a primary receipt MUST be rejected!
    bad_slot = xr("plan", str(p), "--retry-failed", str(failed_p1_file), "--reviewer", "opencode", cwd=env_all)
    assert bad_slot.returncode == 1 and "conflicts with receipt reviewers" in bad_slot.stderr

    # Complete Pass 1 via --retry-failed.
    p1_ok = xr("plan", str(p), "--retry-failed", str(failed_p1_file), cwd=env_all)
    assert p1_ok.returncode == 0, p1_ok.stderr
    completed_p1_file = saved_receipt(p1_ok)

    # Edit plan to S2 and trigger a failed follow-up.
    p.write_text("# Plan\nEdited S2\n", encoding="utf-8")
    fup_fail = xr(
        "plan",
        str(p),
        "--author-family",
        "gemini",
        "--previous",
        str(completed_p1_file),
        cwd=env_all,
        extra_env={"FAKE_EXIT": "1"},
    )
    assert fup_fail.returncode == 2
    failed_fup_file = saved_receipt(fup_fail)

    # On the SAME snapshot S2, --previous directs the caller to --retry-failed so completed leg is preserved.
    same_snap_prev = xr("plan", str(p), "--author-family", "gemini", "--previous", str(completed_p1_file), cwd=env_all)
    assert same_snap_prev.returncode == 1 and "--retry-failed" in same_snap_prev.stderr

    # Reverting plan to S1 and trying to pass old failed Pass-1 receipt in followup_failed MUST be rejected!
    p.write_text("# Plan\nInitial\n", encoding="utf-8")
    reopen_attempt = xr("plan", str(p), "--retry-failed", str(failed_p1_file), cwd=env_all)
    assert reopen_attempt.returncode == 1 and "Pass-1 receipt" in reopen_attempt.stderr

    # Editing plan to S3 (changing snapshot after followup_failed): --retry-failed directs to --previous, and --previous succeeds!
    p.write_text("# Plan\nEdited S3 after failure\n", encoding="utf-8")
    changed_retry = xr("plan", str(p), "--retry-failed", str(failed_fup_file), cwd=env_all)
    assert changed_retry.returncode == 1 and "--previous" in changed_retry.stderr

    recovered_fup = xr("plan", str(p), "--author-family", "gemini", "--previous", str(completed_p1_file), cwd=env_all)
    assert recovered_fup.returncode == 0, recovered_fup.stderr + recovered_fup.stdout
    assert "# Cross-review (follow-up): completed" in recovered_fup.stdout


def test_legacy_cycle_key_migrates_forward_and_shared_tmp_separates_repos(env_all):
    repo1, g1 = make_repo(env_all)
    g1("checkout", "-qb", "feature")
    (repo1 / "a.py").write_text("x = 10\n", encoding="utf-8")
    g1("commit", "-qam", "c1")
    base_sha = g1("rev-parse", "main").strip()

    # Write a legacy PR diff cycle state under sha256("diff\0feature\0<base_sha>\0primary")[:24].
    import hashlib as _hl
    legacy_key = _hl.sha256(f"diff\0feature\0{base_sha}\0primary".encode()).hexdigest()[:24]
    cycles_dir = repo1 / ".git/info/xreview-cycles"
    write_credential(cycles_dir / f"{legacy_key}.json", json.dumps({"state": "followup_completed", "cycle_id": "legacy123"}))

    blocked = xr("diff", "--base", "main", "--author-family", "gemini", cwd=repo1)
    assert blocked.returncode == 1 and "2-pass review limit is reached" in blocked.stderr
    assert not (cycles_dir / f"{legacy_key}.json").exists()  # migrated to canonical key!

    # Two repos sharing a single fallback cycles_dir do not collide on identical branch + base names.
    repo2 = env_all / "second_repo"
    repo2.mkdir()
    g2 = lambda *a: subprocess.run(["git", "-C", str(repo2), *a], check=True, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    g2("init", "-q", "-b", "main"); g2("config", "user.email", "t@t"); g2("config", "user.name", "t")
    (repo2 / "b.py").write_text("y = 1\n", encoding="utf-8"); g2("add", "."); g2("commit", "-qm", "other base")
    g2("checkout", "-qb", "feature")
    (repo2 / "b.py").write_text("y = 2\n", encoding="utf-8"); g2("commit", "-qam", "other feature")

    mod = load("xr_sep_mod", ROOT / "bin/xreview")
    import argparse as _ap
    shared_cycles = env_all / "shared-cycles"
    shared_cycles.mkdir()
    a_diff = _ap.Namespace(mode="diff", target=None, reviewer=None, retry_failed=None, previous=None, base="main")
    k1 = mod.compute_cycle_key(a_diff, repo1, cycles_dir=shared_cycles)[0]
    k2 = mod.compute_cycle_key(a_diff, repo2, cycles_dir=shared_cycles)[0]
    assert k1 != k2


def attempt_log(stderr):
    return Path(stderr.split("attempt diagnostics: ", 1)[1].splitlines()[0])


@pytest.mark.parametrize("reviewer", ["agy", "claude"])
def test_stream_success_requires_a_terminal_event(env_all, reviewer):
    author = "gemini" if reviewer == "claude" else "codex"
    result = xr("plan", str(plan(env_all)), "--reviewer", reviewer, "--author-family", author, cwd=env_all,
                extra_env={"FAKE_NO_TERMINAL": reviewer, "XREVIEW_EXCLUDE_VENDORS": ",".join({"claude", "codex", "agy"} - {reviewer})})
    assert result.returncode == 2 and "exited without a terminal response" in result.stdout
    rows = [json.loads(line) for line in attempt_log(result.stderr).read_text(encoding="utf-8").splitlines()]
    assert rows[-1]["outcome"] == "missing_terminal" and rows[-1]["terminal_status"] is None


def test_attempt_journal_keeps_primary_and_failed_replacement(env_all):
    result = xr("plan", str(plan(env_all)), "--author-family", "codex", cwd=env_all,
                extra_env={"FAKE_EXIT_CLAUDE": "1", "FAKE_EXIT_CODEX": "1", "FAKE_DIAG_CLAUDE": "HTTP 429 SECRET-TOOL-ARG"})
    assert result.returncode == 0, result.stderr
    path = attempt_log(result.stderr)
    assert_private_file(path)
    raw = path.read_text(encoding="utf-8")
    assert "SECRET-TOOL-ARG" not in raw and "Do the thing" not in raw and str(path) not in result.stdout
    rows = [json.loads(line) for line in raw.splitlines()]
    starts = {row["attempt_id"]: row for row in rows if row["state"] == "started"}
    ends = {row["attempt_id"]: row for row in rows if row["state"] == "finished"}
    assert {row["reviewer"]: ends[run_id]["outcome"] for run_id, row in starts.items()} == {
        "agy": "completed", "claude": "quota", "codex": "reviewer_error",
    }
    assert next(row for row in starts.values() if row["reviewer"] == "codex")["replaces"] == "claude"


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_journal_rejects_a_link_and_keeps_existing_files(tmp_path, capsys):
    xr_module = load("xreview", ROOT / "bin/xreview")
    other = tmp_path / "other"
    other.write_text("keep this", encoding="utf-8")
    other.chmod(0o600)
    link = tmp_path / "link.log"
    link.symlink_to(other)
    journal = xr_module.AttemptJournal(tmp_path / "progress.log", str(link))
    assert "could not reuse attempt diagnostics" in capsys.readouterr().err
    journal.write({"state": "finished"})
    assert other.read_text(encoding="utf-8") == "keep this"
    assert journal.path.read_text(encoding="utf-8") == '{"state":"finished"}\n'


def test_fallback_reservation_is_released_for_the_running_peer(env_all):
    # The peer must run past the reservation without depending on process startup speed.
    budget, delay, wait = ("48", "25", "16") if sys.platform == "win32" else ("10", "6", "5")
    result = xr(
        "plan", str(plan(env_all)), "--author-family", "codex", "--timeout", budget, "--pass-timeout", budget,
        cwd=env_all, process_timeout=int(budget) + 10,
        extra_env={
            "FAKE_EXIT_CLAUDE": "1", "FAKE_WAIT_FOR": "agy:codex",
            "FAKE_WAIT_FOR_SECONDS": wait, "FAKE_SLEEP_AGY": delay,
        },
    )
    assert result.returncode == 0, result.stderr + result.stdout
    receipt = load("xreview", ROOT / "bin/xreview").parse_receipt(result.stdout)
    assert set(receipt["completed_reviewers"]) == {"agy", "codex"}, result.stderr + result.stdout


def test_budget_keeps_local_caps_and_releases_the_reservation_to_replacements():
    xr_module = load("xreview", ROOT / "bin/xreview")
    now = [12]
    budget = xr_module.ReviewerBudget(90, 40, clock=lambda: now[0])
    assert budget.poll(72, "auth_cap") == (12, 50, "fallback_reservation")
    assert budget.claim_fallback() and budget.claim_fallback()
    assert budget.poll(72, "auth_cap") == (12, 72, "auth_cap")
    now[0] = 72
    assert budget.poll(120, "review_cap") == (72, 90, "pass_cap")
    now[0] = 90
    assert not xr_module.ReviewerBudget(90, 30, clock=lambda: now[0]).claim_fallback()


def test_first_expiry_releases_reservation_before_cleanup():
    xr_module = load("xreview", ROOT / "bin/xreview")
    budget = xr_module.ReviewerBudget(90, 40, clock=lambda: 50)
    assert budget.poll(72, "review_cap") == (50, 50, "fallback_reservation")
    assert budget.poll(72, "review_cap", expire_for="claude") == (50, 50, "fallback_reservation")
    assert budget.poll(72, "review_cap", expire_for="agy") == (50, 72, "review_cap")
    assert budget.claim_fallback()


@pytest.mark.parametrize("failure", ["local_cap", "reviewer_exit"])
def test_failure_before_reservation_expires_protects_peer(failure):
    xr_module = load("xreview", ROOT / "bin/xreview")
    now = [49]
    budget = xr_module.ReviewerBudget(90, 40, clock=lambda: now[0])
    if failure == "local_cap":
        assert budget.poll(49, "review_cap", expire_for="claude") == (49, 49, "review_cap")
    else:
        budget.reviewer_failed("claude")
    now[0] = 50
    assert budget.poll(72, "review_cap", expire_for="agy") == (50, 72, "review_cap")
    assert budget.claim_fallback()


def test_two_slow_primaries_do_not_both_lose_the_reservation(env_all):
    result = xr("plan", str(plan(env_all)), "--author-family", "codex", "--timeout", "10", "--pass-timeout", "10",
                cwd=env_all, extra_env={"FAKE_SLEEP_AGY": "6", "FAKE_SLEEP_CLAUDE": "6"})
    assert result.returncode == 0, result.stderr + result.stdout
    rows = [json.loads(line) for line in attempt_log(result.stderr).read_text(encoding="utf-8").splitlines()]
    assert sum(row.get("deadline_cause") == "fallback_reservation" for row in rows) == 1


def test_running_auth_rechecks_reservation_until_its_own_cap(monkeypatch):
    xr_module = load("xreview", ROOT / "bin/xreview")
    now = [10]
    clock = lambda: now[0]
    budget = xr_module.ReviewerBudget(100, 60, clock=clock)
    monkeypatch.setattr(xr_module.time, "monotonic", clock)

    class Proc:
        stdin = stdout = stderr = None

        def close(self):
            pass

        def communicate(self, **kwargs):
            if now[0] == 10:
                now[0] = 39
                assert budget.claim_fallback()
            elif now[0] == 39:
                now[0] = 55
            else:
                now[0] = 70
            raise subprocess.TimeoutExpired("fake auth", 0.1)

    proc = Proc()
    if sys.platform == "win32":
        monkeypatch.setattr(xr_module.platform, "JobProcess", lambda *a, **k: proc)
    else:
        monkeypatch.setattr(xr_module.subprocess, "Popen", lambda *a, **k: proc)
    killed = []
    monkeypatch.setattr(xr_module, "kill_group", killed.append)
    with pytest.raises(xr_module.ReviewTimeout) as err:
        xr_module.run(["fake", "auth"], timeout=60, budget=budget, timeout_cause="auth_cap")
    assert err.value.cause == "auth_cap" and err.value.timeout == 60 and killed == [proc]


@pytest.mark.skipif(sys.platform == "win32", reason="simulates the POSIX selector and non-blocking pipes")
def test_deadline_drains_a_ready_terminal_event_across_chunks(tmp_path, monkeypatch):
    xr_module = load("xreview", ROOT / "bin/xreview")
    stdin_read, stdin_write = os.pipe()
    stdout_read, stdout_write = os.pipe()
    os.close(stdout_write)
    raw = (json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": GOOD + " " * 70_000}}) + "\n").encode()
    chunks = iter([raw[:65_536], raw[65_536:], b""])
    monkeypatch.setattr(xr_module.os, "read", lambda fd, size: next(chunks) if fd == stdout_read else b"")
    monkeypatch.setattr(xr_module.time, "monotonic", lambda: 0)

    class Proc:
        stdin = os.fdopen(stdin_write, "wb")
        stdout = os.fdopen(stdout_read, "rb")

        def poll(self):
            return None

    proc = Proc()
    polls = iter([(0, 1, "review_cap"), (1, 1, "review_cap")])

    class Budget:
        def poll(self, *_, **kwargs):
            return next(polls)

    monkeypatch.setattr(xr_module.subprocess, "Popen", lambda *a, **k: proc)
    killed = []
    monkeypatch.setattr(xr_module, "kill_group", killed.append)
    progress = xr_module.Progress("test", tmp_path / "progress", ["agy"])
    journal = xr_module.AttemptJournal(progress.path)
    attempt = xr_module.Attempt(journal, "agy", "gemini-4-neon-medium", "medium", {})
    try:
        code, report, _ = xr_module.run_reviewer(["agy"], "agy", "test", {}, tmp_path, 1, progress,
                                                multi=False, budget=Budget(), attempt=attempt)
    finally:
        os.close(stdin_read)
        progress.f.close()
    assert code == 0 and report.strip() == GOOD.strip() and killed == [proc]
    assert attempt.terminal == "success" and attempt.shutdown == "terminated_after_result"


def test_pr_records_validation_pending_if_fallback_uses_last_of_pass(env_all, monkeypatch, capsys):
    repo, g = make_repo(env_all)
    fake_gh(env_all, head=g("rev-parse", "HEAD").strip())
    monkeypatch.chdir(repo)
    monkeypatch.setenv("FAKE_EXIT_CLAUDE", "1")
    xr_module = load_xreview_with_fake_env(monkeypatch)
    original = xr_module.run_review_attempt

    def finish_at_deadline(reviewer, *args):
        result = original(reviewer, *args)
        if reviewer == "codex":
            xr_module.active_pass.deadline = time.monotonic() - 1
        return result

    monkeypatch.setattr(xr_module, "run_review_attempt", finish_at_deadline)
    code = xr_module.main(["pr", "7", "--author-family", "codex", "--no-post"])
    output = capsys.readouterr()
    metadata = xr_module.parse_receipt(output.out)
    assert code == 2 and metadata["validation_pending"]
    assert set(metadata["completed_reviewers"]) == {"agy", "codex"}
    assert "timed out" in output.out


def test_retry_model_changes_only_the_named_failed_leg(env_all):
    p = plan(env_all)
    args = ("plan", str(p), "--author-family", "codex")
    exclude = {"XREVIEW_EXCLUDE_VENDORS": "codex"}
    first = xr(*args, cwd=env_all, extra_env={**exclude, "XREVIEW_MODEL_AGY": "gemini-4-carbon-high",
                                          "FAKE_EXIT_AGY": "1", "FAKE_EXIT_CLAUDE": "1"})
    assert first.returncode == 2
    receipt = env_all / "PLAN.review-1-claude+agy.md"
    saved = receipt.read_text(encoding="utf-8")
    assert "attempt_log" not in saved
    count = len(calls(env_all))
    retries = ["agy=arbitrary-model", "agy=grok-4.5"]
    for override in retries:
        refused = xr(*args, "--retry-failed", str(receipt), "--retry-model", override, cwd=env_all, extra_env=exclude)
        assert refused.returncode == 1 and "--retry-model" in refused.stderr
    assert len(calls(env_all)) == count
    result = xr(*args, "--retry-failed", str(receipt), "--retry-model", "agy=gemini-4-neon-medium", cwd=env_all,
                extra_env={**exclude, "XREVIEW_MODEL_AGY": "gemini-4-carbon-high", "XREVIEW_MODEL_CLAUDE": "claude-sonnet"})
    assert result.returncode == 0, result.stderr + result.stdout
    metadata = load("xreview", ROOT / "bin/xreview").parse_receipt(result.stdout)
    assert metadata["models"] == {"claude": "claude-opus-5-5", "agy": "gemini-4-neon-medium"}
    assert metadata["efforts"]["agy"] == "medium"
    picked = calls(env_all)[count:]
    assert [c["tool"] for c in picked].count("claude") == 2
    assert [c["tool"] for c in picked].count("agy") == 2


def test_retry_model_requires_a_failed_receipt(env_all):
    output = xr("plan", str(plan(env_all)), "--retry-model", "agy=gemini-4-neon-medium", cwd=env_all)
    assert output.returncode == 2 and "with --retry-failed" in output.stderr
    assert not calls(env_all)


def test_opencode_go_reviewer_runs_via_claude_with_go_config_and_separate_slot(env_all):
    p = plan(env_all)
    cfg = env_all / "private/opencode-go.json"
    write_credential(cfg, json.dumps({
        "ANTHROPIC_BASE_URL": "https://opencode.ai/inference/go/anthropic",
        "ANTHROPIC_AUTH_TOKEN": "test-go-token",
    }))
    go_env = {
        "T3CODE_THREAD_ID": "test",
        "CLAUDE_CODE_PLUGIN_DIRS": "/chat-only/plugin",
        "XREVIEW_OPENCODE_GO_CONFIG": str(cfg),
        "ANTHROPIC_API_KEY": "leaked-api-key",
        "ANTHROPIC_CUSTOM_HEADERS": "x-gateway: secret",
        "FAKE_EXPECT_BASE_URL": "https://opencode.ai/inference/go/anthropic",
        "FAKE_EXPECT_AUTH_TOKEN": "test-go-token",
    }
    r = xr(
        "plan", str(p), "--author-family", "claude", "--reviewer", "opencode", "--model", "glm-5.3[1m]",
        cwd=env_all, extra_env=go_env,
    )
    assert r.returncode == 0, r.stderr + r.stdout
    xr_mod = load("xreview", ROOT / "bin/xreview")
    rec = xr_mod.parse_receipt(r.stdout)
    assert rec["reviewers"] == ["opencode"]
    assert rec["slot"] == "opencode-extra"
    assert rec["models"] == {"opencode": "glm-5.3"}
    recorded = calls(env_all)
    assert len(recorded) == 1
    assert recorded[0]["tool"] == "claude"
    assert recorded[0]["args"][recorded[0]["args"].index("--model") + 1] == "glm-5.3"
    assert "ANTHROPIC_BASE_URL" in recorded[0]["env"]
    assert "CLAUDE_CONFIG_DIR" in recorded[0]["env"]
    assert "CLAUDE_CODE_PLUGIN_DIRS" not in recorded[0]["env"]
    assert "ANTHROPIC_API_KEY" not in recorded[0]["env"]
    assert "ANTHROPIC_CUSTOM_HEADERS" not in recorded[0]["env"]

    # Follow-up with --previous alone preserves Pass-1 model (glm-5.3) even when XREVIEW_MODEL_OPENCODE is set.
    pass1 = env_all / "PLAN.review-1-glm-5.3.md"
    p.write_text(p.read_text(encoding="utf-8") + "\nRefined step.\n", encoding="utf-8")
    followup = xr(
        "plan", str(p), "--author-family", "claude", "--previous", str(pass1),
        cwd=env_all, extra_env={**go_env, "XREVIEW_MODEL_OPENCODE": "kimi", "XREVIEW_MODEL": "qwen"},
    )
    assert followup.returncode == 0, followup.stderr + followup.stdout
    frec = xr_mod.parse_receipt(followup.stdout)
    assert frec["reviewers"] == ["opencode"]
    assert frec["models"] == {"opencode": "glm-5.3"}

    # Running opencode-extra does not consume the primary review cycle.
    primary = xr("plan", str(p), "--author-family", "claude", cwd=env_all)
    assert primary.returncode == 0, primary.stderr + primary.stdout


def test_opencode_go_reviewer_validates_endpoint_models_exclusions_and_family(env_all):
    p = plan(env_all)
    for bad_url in (
        "https://opencode.ai/inference/anthropic",
        "https://opencode.ai/inference/go/v1",
        "https://opencode.ai/inference/go/anthropic/v1/messages",
    ):
        bad_cfg = env_all / "private/bad.json"
        write_credential(bad_cfg, json.dumps({"ANTHROPIC_BASE_URL": bad_url, "ANTHROPIC_AUTH_TOKEN": "test-token"}))
        bad_endpoint = xr(
            "plan", str(p), "--author-family", "claude", "--reviewer", "opencode",
            cwd=env_all, extra_env={"XREVIEW_OPENCODE_GO_CONFIG": str(bad_cfg)},
        )
        assert bad_endpoint.returncode == 2
        assert "https://opencode.ai/inference/go/anthropic" in bad_endpoint.stdout

    good_cfg = env_all / "private/opencode-go.json"
    write_credential(good_cfg, json.dumps({
        "ANTHROPIC_BASE_URL": "https://opencode.ai/inference/go/anthropic",
        "ANTHROPIC_AUTH_TOKEN": "test-go-token",
    }))
    non_go = xr(
        "plan", str(p), "--author-family", "gemini", "--reviewer", "opencode", "--model", "claude-opus-5-5",
        cwd=env_all, extra_env={"XREVIEW_OPENCODE_GO_CONFIG": str(good_cfg)},
    )
    assert non_go.returncode == 1 and "unsupported OpenCode Go model" in non_go.stderr

    other = env_all / "OTHER.md"
    other.write_text("# Plan\n", encoding="utf-8")
    same_family = xr(
        "plan", str(other), "--author-family", "claude", "--reviewer", "opencode", "--model", "claude-haiku-5-5",
        cwd=env_all, extra_env={"XREVIEW_OPENCODE_GO_CONFIG": str(good_cfg)},
    )
    assert same_family.returncode == 0 and "**Same-family reviewer:** opencode" in same_family.stdout

    third = env_all / "THIRD.md"
    third.write_text("# Plan\n", encoding="utf-8")
    unknown_author = xr("plan", str(third), "--reviewer", "opencode", "--model", "claude-haiku-5-5", cwd=env_all,
                        extra_env={"XREVIEW_OPENCODE_GO_CONFIG": str(good_cfg)})
    assert unknown_author.returncode == 1 and "label a same-family review" in unknown_author.stderr

    grok = xr("plan", str(p), "--author-family", "claude", "--reviewer", "opencode", "--model", "grok-4.7", cwd=env_all)
    assert grok.returncode == 1 and "unsupported OpenCode Go model" in grok.stderr

    excluded_agy = xr(
        "plan", str(p), "--author-family", "claude", "--reviewer", "opencode", "--model", "gemini-4-argon",
        cwd=env_all, extra_env={"XREVIEW_OPENCODE_GO_CONFIG": str(good_cfg), "XREVIEW_EXCLUDE_VENDORS": "agy"},
    )
    assert excluded_agy.returncode == 1 and "excluded by policy" in excluded_agy.stderr

    cross_family = xr(
        "plan", str(p), "--author-family", "gemini", "--reviewer", "opencode", "--model", "claude-haiku-5-5",
        cwd=env_all, extra_env={"XREVIEW_OPENCODE_GO_CONFIG": str(good_cfg)},
    )
    assert cross_family.returncode == 0, cross_family.stderr + cross_family.stdout
    rec = load("xreview", ROOT / "bin/xreview").parse_receipt(cross_family.stdout)
    assert rec["models"] == {"opencode": "claude-haiku-5-5"}


def test_opencode_go_retry_model_and_no_replacement(env_all):
    p = plan(env_all)
    cfg = env_all / "private/opencode-go.json"
    write_credential(cfg, json.dumps({
        "ANTHROPIC_BASE_URL": "https://opencode.ai/inference/go/anthropic",
        "ANTHROPIC_AUTH_TOKEN": "test-go-token",
    }))
    first = xr(
        "plan", str(p), "--author-family", "claude", "--reviewer", "opencode", "--model", "deepseek-v4-pro",
        cwd=env_all, extra_env={"XREVIEW_OPENCODE_GO_CONFIG": str(cfg), "FAKE_EXIT_CLAUDE": "1"},
    )
    assert first.returncode == 2
    assert all(c["tool"] == "claude" for c in calls(env_all))
    receipt = env_all / "PLAN.review-1-deepseek-v4-pro.md"
    wrong_family = xr(
        "plan", str(p), "--author-family", "claude",
        "--retry-failed", str(receipt), "--retry-model", "opencode=qwen4-max",
        cwd=env_all, extra_env={"XREVIEW_OPENCODE_GO_CONFIG": str(cfg)},
    )
    assert wrong_family.returncode == 1 and "--retry-model" in wrong_family.stderr
    retried = xr(
        "plan", str(p), "--author-family", "claude",
        "--retry-failed", str(receipt), "--retry-model", "opencode=deepseek-v4.1-flash",
        cwd=env_all, extra_env={"XREVIEW_OPENCODE_GO_CONFIG": str(cfg)},
    )
    assert retried.returncode == 0, retried.stderr + retried.stdout
    rec = load("xreview", ROOT / "bin/xreview").parse_receipt(retried.stdout)
    assert rec["models"] == {"opencode": "deepseek-v4.1-flash"}


def test_load_opencode_go_config_supports_jail_provider_env_and_env_fallback(tmp_path, monkeypatch):
    xr_mod = load("xreview", ROOT / "bin/xreview")
    set_profile(monkeypatch, tmp_path)
    monkeypatch.delenv("XREVIEW_OPENCODE_GO_CONFIG", raising=False)
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)

    jail_cfg = tmp_path / "private/provider-env.json"
    write_credential(jail_cfg, json.dumps({
        "ANTHROPIC_BASE_URL": "https://opencode.ai/inference/go/anthropic/",
        "ANTHROPIC_AUTH_TOKEN": "jail-token",
    }))
    monkeypatch.setattr(xr_mod, "JAIL_PROVIDER_ENV_PATH", jail_cfg)

    url, token, err = xr_mod.load_opencode_go_config()
    assert (url, token, err) == ("https://opencode.ai/inference/go/anthropic", "jail-token", None)

    # Explicit XREVIEW_OPENCODE_GO_CONFIG never falls through to Jail or env.
    monkeypatch.setenv("XREVIEW_OPENCODE_GO_CONFIG", str(tmp_path / "missing.json"))
    url, token, err = xr_mod.load_opencode_go_config()
    assert url is None and token is None and "not found" in err

    # Inherited env fallback works when neither file exists, and rejects non-Go URLs.
    monkeypatch.delenv("XREVIEW_OPENCODE_GO_CONFIG")
    jail_cfg.unlink()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://opencode.ai/inference/go/anthropic")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "env-token")
    url, token, err = xr_mod.load_opencode_go_config()
    assert (url, token, err) == ("https://opencode.ai/inference/go/anthropic", "env-token", None)

    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://user:secret@example.com/inference/anthropic")
    url, token, err = xr_mod.load_opencode_go_config()
    assert url is None and token is None and "https://opencode.ai/inference/go/anthropic" in err
    assert "secret" not in err and "example.com" not in err

    # Non-Go /run/provider-env.json falls through to valid Go env vars.
    jail_cfg.write_text(json.dumps({"OTHER_PROVIDER_URL": "https://other.example"}), encoding="utf-8")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://opencode.ai/inference/go/anthropic")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "env-token")
    url, token, err = xr_mod.load_opencode_go_config()
    assert (url, token, err) == ("https://opencode.ai/inference/go/anthropic", "env-token", None)


@pytest.mark.parametrize(
    "author, expected_reviewer, expected_model",
    [
        ("claude", "codex", "gpt-6.2-sol"),
        ("codex", "claude", "claude-opus-5-5"),
        ("gemini", "claude", "claude-opus-5-5"),
        ("grok", "claude", "claude-opus-5-5"),
    ],
)
def test_handoff_runs_single_opposing_primary_reviewer(env_all, author, expected_reviewer, expected_model):
    brief = env_all / f"HANDOFF_{author.upper()}.md"
    brief.write_text("# Handoff\nCarry out step 1.\n", encoding="utf-8")
    r = xr("handoff", str(brief), "--author-family", author, "--brief", "hand off work", cwd=env_all)
    assert r.returncode == 0, r.stderr + r.stdout
    rec = load("xreview", ROOT / "bin/xreview").parse_receipt(r.stdout)
    assert rec["reviewers"] == [expected_reviewer]
    assert rec["completed_reviewers"] == [expected_reviewer]
    assert rec["mode_note"] == "1-reviewer mode (handoff)"
    saved = env_all / f"HANDOFF_{author.upper()}.review-1-{expected_model}.md"
    assert saved.is_file()
    assert reviewed_by(env_all) == {expected_reviewer}


def test_handoff_followup_diffs_brief_and_enforces_two_pass_limit(env_all):
    brief = env_all / "HANDOFF_CYCLE.md"
    brief.write_text("# Handoff\nInitial step.\n", encoding="utf-8")
    r1 = xr("handoff", str(brief), "--author-family", "claude", cwd=env_all)
    assert r1.returncode == 0, r1.stderr + r1.stdout
    pass1 = env_all / "HANDOFF_CYCLE.review-1-gpt-6.2-sol.md"
    assert pass1.is_file()

    brief.write_text("# Handoff\nRevised step.\n", encoding="utf-8")
    r2 = xr("handoff", str(brief), "--previous", str(pass1), cwd=env_all)
    assert r2.returncode == 0, r2.stderr + r2.stdout
    rec2 = load("xreview", ROOT / "bin/xreview").parse_receipt(r2.stdout)
    assert rec2["reviewers"] == ["codex"]
    assert rec2["followup"] is True
    followup = [c for c in calls(env_all) if c["tool"] == "codex" and "-o" in c["args"]][-1]
    assert "-Initial step." in followup["stdin"] and "+Revised step." in followup["stdin"]

    brief.write_text("# Handoff\nThird step.\n", encoding="utf-8")
    r3 = xr("handoff", str(brief), "--previous", str(pass1), cwd=env_all)
    assert r3.returncode == 1
    assert "2-pass review limit is reached" in r3.stderr


def reviewed_by(env_all):
    """Reviewers that received a review prompt, ignoring auth and version probes."""
    return {
        c["tool"] for c in calls(env_all)
        if (c["tool"] in ("claude", "agy") and "-p" in c["args"]) or (c["tool"] == "codex" and "-o" in c["args"])
        or (c["tool"] == "grok" and c["prompt_file"])
    }


def test_plan_and_handoff_share_one_cycle_per_file(env_all):
    brief = env_all / "SHARED.md"
    brief.write_text("# Brief\nStep one.\n", encoding="utf-8")
    first = xr("plan", str(brief), "--author-family", "claude", cwd=env_all)
    assert first.returncode == 0, first.stderr + first.stdout
    plan_receipt = env_all / "SHARED.review-1-codex+agy.md"
    assert plan_receipt.is_file()
    count = len(calls(env_all))
    again = xr("handoff", str(brief), "--author-family", "claude", cwd=env_all)
    assert again.returncode == 1 and "already has a plan review cycle" in again.stderr
    brief.write_text("# Brief\nStep one, revised.\n", encoding="utf-8")
    crossed = xr("handoff", str(brief), "--previous", str(plan_receipt), cwd=env_all)
    assert crossed.returncode == 1 and "already has a plan review cycle" in crossed.stderr
    assert len(calls(env_all)) == count


def test_handoff_retry_keeps_its_mode_and_explicit_reviewer_works(env_all):
    brief = env_all / "HANDOFF_RETRY.md"
    brief.write_text("# Handoff\nRetry me.\n", encoding="utf-8")
    failed = xr("handoff", str(brief), "--author-family", "claude", cwd=env_all,
                extra_env={"FAKE_EXIT": "1"})
    assert failed.returncode == 2
    receipt = next(env_all.glob("HANDOFF_RETRY.review-1-*.md"))
    wrong_mode = xr("plan", str(brief), "--retry-failed", str(receipt), cwd=env_all)
    assert wrong_mode.returncode == 1 and "already has a handoff review cycle" in wrong_mode.stderr
    retried = xr("handoff", str(brief), "--retry-failed", str(receipt), cwd=env_all)
    assert retried.returncode == 0, retried.stderr + retried.stdout
    assert load("xreview", ROOT / "bin/xreview").parse_receipt(retried.stdout)["completed_reviewers"] == ["codex"]

    named = env_all / "HANDOFF_NAMED.md"
    named.write_text("# Handoff\nUse Antigravity.\n", encoding="utf-8")
    before = len(calls(env_all))
    picked = xr("handoff", str(named), "--author-family", "claude", "--reviewer", "agy", cwd=env_all)
    assert picked.returncode == 0, picked.stderr + picked.stdout
    assert load("xreview", ROOT / "bin/xreview").parse_receipt(picked.stdout)["reviewers"] == ["agy"]
    assert {c["tool"] for c in calls(env_all)[before:] if "-p" in c["args"] or "-o" in c["args"]} == {"agy"}


def test_handoff_model_needs_a_named_reviewer(env_all):
    brief = env_all / "HANDOFF_MODEL.md"
    brief.write_text("# Handoff\nPick a model.\n", encoding="utf-8")
    r = xr("handoff", str(brief), "--author-family", "claude", "--model", "gpt-6.2-sol", cwd=env_all)
    assert r.returncode == 2 and "--model requires --reviewer" in r.stderr
    assert not calls(env_all)


# ---- replacements, same-family reviews and the model note ----

def receipt_of(result):
    return load("xreview", ROOT / "bin/xreview").parse_receipt(result.stdout)


def model_note(env):
    return Path(os.environ["HOME"], ".local/share/chief/models.json")


def set_note(env, **until):
    note = model_note(env)
    write_credential(note, json.dumps({"version": 1, "unavailable": {
        name: {"until": value, "reason": "test limit"} for name, value in until.items()}}))


def reviews(env, tool):
    return [c for c in calls(env) if c["tool"] == tool and ("-p" in c["args"] or "-o" in c["args"])]


@pytest.mark.parametrize("failure", ["HTTP 429 usage limit", "vendor connection failed"])
def test_failed_reviewer_is_replaced_without_a_retry_and_stays_replaced(env_all, failure):
    p = plan(env_all)
    r1 = xr("plan", str(p), "--author-family", "gemini", cwd=env_all,
            extra_env={"FAKE_EXIT_CODEX": "1", "FAKE_DIAG_CODEX": failure, "FAKE_WAIT_FOR": "claude:agy",
                       "FAKE_REVIEW_AGY": GOOD.replace("None.", "Replacement finding.", 1)})
    assert r1.returncode == 0, r1.stderr + r1.stdout
    receipt = receipt_of(r1)
    assert receipt["slot"] == "primary" and receipt["completed_reviewers"] == ["claude", "agy"]
    assert receipt["same_family_reviewers"] == ["agy"] and not receipt["failed_reviewers"]
    assert receipt["failures"][0]["reviewer"] == "codex" and receipt["failures"][0]["replaced_by"] == "agy"
    assert "same-family) — completed" in r1.stdout and "**Same-family reviewer:** agy" in r1.stdout
    log = progress_log(r1.stderr).read_text(encoding="utf-8")
    assert "XREVIEW-FAILED codex (gpt-6.2-sol): " in log and failure in log and "replaced by agy" in log
    assert len(reviews(env_all, "codex")) == 1
    p.write_text("# Plan\nEdited\n", encoding="utf-8")
    r2 = xr("plan", str(p), "--previous", str(env_all / "PLAN.review-1-claude+agy.md"), cwd=env_all)
    assert r2.returncode == 0, r2.stderr + r2.stdout
    assert "Replacement finding." in reviews(env_all, "agy")[-1]["stdin"] and len(reviews(env_all, "codex")) == 1


@pytest.mark.parametrize("author, broken, expected", [
    ("claude", ["codex"], ["claude", "agy"]),
    ("codex", ["claude"], ["codex", "agy"]),
    ("gemini", ["claude"], ["agy", "codex"]),
    ("grok", ["claude"], ["agy", "codex"]),
])
def test_other_providers_come_before_the_authors_family(env_all, author, broken, expected):
    r = xr("plan", str(plan(env_all)), "--author-family", author, cwd=env_all,
           extra_env={f"FAKE_EXIT_{name.upper()}": "1" for name in broken})
    assert r.returncode == 0, r.stderr
    receipt = receipt_of(r)
    assert receipt["completed_reviewers"] == expected
    assert receipt["same_family_reviewers"] == ([] if author == "grok" else [expected[0]])


def test_same_family_prompt_says_so_and_is_not_the_default(env_all):
    p = plan(env_all)
    r = xr("plan", str(p), "--author-family", "claude", cwd=env_all, extra_env={"FAKE_EXIT_CODEX": "1"})
    assert "the author used your model family" in reviews(env_all, "claude")[0]["stdin"]
    assert "You are the cross-model reviewer" in reviews(env_all, "agy")[0]["stdin"]
    named = env_all / "NAMED.md"
    named.write_text("# Plan\n", encoding="utf-8")
    explicit = xr("plan", str(named), "--reviewer", "claude", cwd=env_all, extra_env={"CLAUDECODE": "1"})
    assert explicit.returncode == 0 and "**Same-family reviewer:** claude" in explicit.stdout
    assert r.returncode == 0


def test_one_same_family_session_finishes_when_both_reviewers_fail(env_all):
    r = xr("plan", str(plan(env_all)), "--author-family", "gemini", cwd=env_all,
           extra_env={"FAKE_EXIT_CLAUDE": "1", "FAKE_EXIT_CODEX": "1"})
    assert r.returncode == 0, r.stderr + r.stdout
    receipt = receipt_of(r)
    assert receipt["completed_reviewers"] == ["agy"] and "1-reviewer mode" in receipt["mode_note"]
    assert len(reviews(env_all, "agy")) == 1


def test_only_a_pass_without_any_reviewer_asks_the_user(env_all):
    p = plan(env_all)
    r = xr("plan", str(p), "--author-family", "claude", "--brief", "it's a goal", cwd=env_all, extra_env={"FAKE_EXIT": "1"})
    assert r.returncode == 2
    step = next_step(r.stderr)
    assert step.startswith("XREVIEW-NEXT ask-user. No reviewer could run: ")
    assert all(name in step for name in ("codex (", "agy (", "claude ("))
    assert [len(reviews(env_all, name)) for name in ("codex", "agy", "claude")] == [1, 1, 1]


def test_replacement_checks_the_replaced_reviewers_findings(env_all):
    p = plan(env_all)
    r1 = xr("plan", str(p), "--author-family", "gemini", cwd=env_all,
            extra_env={"FAKE_REVIEW_CLAUDE": GOOD.replace("None.", "Claude finding.", 1),
                       "FAKE_REVIEW_CODEX": GOOD.replace("None.", "Codex finding.", 1)})
    assert r1.returncode == 0, r1.stderr
    p.write_text("# Plan\nEdited\n", encoding="utf-8")
    r2 = xr("plan", str(p), "--previous", str(env_all / "PLAN.review-1-claude+codex.md"), cwd=env_all,
            extra_env={"FAKE_EXIT_CODEX": "1"})
    assert r2.returncode == 0, r2.stderr + r2.stdout
    prompt = reviews(env_all, "agy")[0]["stdin"]
    assert "The earlier review by codex" in prompt and "Codex finding." in prompt and "Claude finding." not in prompt


def test_replacement_ignores_the_failed_reviewers_model_override(env_all):
    p = plan(env_all)
    override = {"XREVIEW_MODEL": "gpt-6.1-sol"}
    r1 = xr("plan", str(p), "--author-family", "claude", "--reviewer", "codex", cwd=env_all,
            extra_env={**override, "FAKE_EXIT_CODEX": "1"})
    assert r1.returncode == 0, r1.stderr + r1.stdout
    p.write_text("# Plan\nEdited\n", encoding="utf-8")
    r2 = xr("plan", str(p), "--previous", str(env_all / "PLAN.review-1-gemini-4-hydrogen-high.md"), cwd=env_all,
            extra_env=override)
    assert r2.returncode == 0 and "agy / gemini-4-hydrogen-high / effort high" in r2.stdout


def test_stalled_reviewer_leaves_time_for_a_replacement(env_all):
    budget = "20" if sys.platform == "win32" else "4"
    r = xr("plan", str(plan(env_all)), "--author-family", "gemini", "--timeout", "10", "--pass-timeout", budget,
           cwd=env_all, process_timeout=int(budget) + 16, extra_env={"FAKE_SLEEP_CODEX": "30"})
    assert r.returncode == 0, r.stderr + r.stdout
    assert receipt_of(r)["failures"][0]["replaced_by"] == "agy" and "killed after" in progress_log(r.stderr).read_text(encoding="utf-8")


def test_pass_without_time_for_a_replacement_retries_with_the_next_reviewer(env_all, monkeypatch, capsys):
    p = plan(env_all)
    monkeypatch.chdir(env_all)
    module = load_xreview_with_fake_env(monkeypatch)
    monkeypatch.setattr(module.ReviewerBudget, "claim_fallback", lambda self: False)
    monkeypatch.setenv("FAKE_EXIT_CODEX", "1")
    assert module.main(["plan", str(p), "--author-family", "gemini"]) == 2
    err = capsys.readouterr().err
    step = next_step(err)
    assert step.startswith("XREVIEW-NEXT retry now")
    monkeypatch.delenv("FAKE_EXIT_CODEX")
    plain = xr("plan", str(p), "--author-family", "gemini", cwd=env_all)
    assert plain.returncode == 1 and "--retry-failed" in plain.stderr
    again = run_retry(step.splitlines()[1], cwd=env_all)
    assert again.returncode == 0, again.stderr
    assert receipt_of(again)["completed_reviewers"] == ["claude", "agy"]
    assert "XREVIEW-FAILED codex" in again.stderr and "replaced by agy" in again.stderr
    assert [(f["reviewer"], f["replaced_by"]) for f in receipt_of(again)["failures"]] == [("codex", "agy")]
    assert len(reviews(env_all, "codex")) == len(reviews(env_all, "claude")) == 1


def test_retry_keeps_the_t3_route_check_and_starts_over_when_all_failed(env_all):
    p = plan(env_all)
    failed = xr("plan", str(p), "--author-family", "gemini", cwd=env_all, extra_env={"FAKE_EXIT": "1"})
    assert failed.returncode == 2
    report = next(env_all.glob("PLAN.review-1-*.md"))
    blocked = xr("plan", str(p), "--retry-failed", str(report), cwd=env_all, extra_env={"T3CODE_THREAD_ID": "test"})
    assert blocked.returncode == 2 and "orchestrator_capabilities" in blocked.stderr
    retried = xr("plan", str(p), "--retry-failed", str(report), "--cli-fallback", "no-eligible-reviewers", cwd=env_all,
                 extra_env={"T3CODE_THREAD_ID": "test"})
    assert retried.returncode == 0, retried.stderr + retried.stdout
    assert receipt_of(retried)["completed_reviewers"] == ["claude", "codex"]


def test_one_reviewer_pass_keeps_its_followup_on_that_reviewer(env_all):
    p = plan(env_all)
    only = {"XREVIEW_EXCLUDE_VENDORS": "agy"}
    r1 = xr("plan", str(p), "--author-family", "gemini", cwd=env_all, extra_env={**only, "FAKE_EXIT_CODEX": "1"})
    assert r1.returncode == 0 and "1-reviewer mode" in r1.stdout
    p.write_text("# Plan\nV2\n", encoding="utf-8")
    r2 = xr("plan", str(p), "--previous", str(env_all / "PLAN.review-1-claude+codex.md"), cwd=env_all, extra_env=only)
    assert r2.returncode == 0, r2.stderr + r2.stdout
    assert len(reviews(env_all, "codex")) == 1 and "1-reviewer mode" in r2.stdout


def test_followup_replaces_a_grok_reviewer_from_an_older_receipt(env_all):
    p = plan(env_all)
    r1 = xr("plan", str(p), "--author-family", "claude", cwd=env_all)
    assert r1.returncode == 0
    report = env_all / "PLAN.review-1-codex+agy.md"
    report.write_text(report.read_text(encoding="utf-8").replace('"agy"', '"grok"').replace("reviewer:agy:", "reviewer:grok:"), encoding="utf-8")
    p.write_text("# Plan\nEdited\n", encoding="utf-8")
    r2 = xr("plan", str(p), "--previous", str(report), cwd=env_all)
    assert r2.returncode == 0, r2.stderr
    assert receipt_of(r2)["completed_reviewers"] == ["codex", "agy"]
    assert "The earlier review by grok" in reviews(env_all, "agy")[-1]["stdin"]


def test_grok_is_not_a_reviewer(env_all):
    for option in ("--reviewer", "--followup-reviewer", "--native-reviewer"):
        assert xr("plan", str(plan(env_all)), option, "grok", cwd=env_all).returncode == 2
    r = xr("plan", str(plan(env_all)), "--author-family", "grok", cwd=env_all)
    assert r.returncode == 0 and receipt_of(r)["completed_reviewers"] == ["claude", "codex"]


def test_handoff_uses_the_next_provider_when_its_reviewer_cannot_run(env_all):
    for name, settings in (("EXCL", {"XREVIEW_EXCLUDE_VENDORS": "codex"}), ("FAIL", {"FAKE_EXIT_CODEX": "1"})):
        brief = env_all / f"{name}.md"
        brief.write_text("# Handoff\n", encoding="utf-8")
        r = xr("handoff", str(brief), "--author-family", "claude", cwd=env_all, extra_env=settings)
        assert r.returncode == 0, r.stderr + r.stdout
        assert receipt_of(r)["completed_reviewers"] == ["agy"]


def test_failed_plan_pass_cannot_be_replaced_by_a_handoff(env_all):
    p = plan(env_all)
    assert xr("plan", str(p), "--author-family", "claude", cwd=env_all, extra_env={"FAKE_EXIT": "1"}).returncode == 2
    count = len(calls(env_all))
    switched = xr("handoff", str(p), "--author-family", "claude", cwd=env_all)
    assert switched.returncode == 1 and "already has a plan review cycle" in switched.stderr
    assert len(calls(env_all)) == count


def test_ambiguous_model_and_recursive_child_are_rejected(env_all):
    p = plan(env_all)
    ambig = xr("plan", str(p), "--author-family", "gemini", cwd=env_all, extra_env={"XREVIEW_MODEL": "claude-opus-5-5"})
    assert ambig.returncode == 1 and "XREVIEW_MODEL is ambiguous" in ambig.stderr
    rec = xr("plan", str(p), "--author-family", "gemini", cwd=env_all, extra_env={"XREVIEW_CHILD": "1"})
    assert rec.returncode == 1 and "recursive" in rec.stderr


def test_usage_limit_is_recorded_skipped_by_later_passes_and_cleared_on_success(env_all):
    message = "Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 128h2m57s."
    r = xr("plan", str(plan(env_all)), "--author-family", "claude", cwd=env_all,
           extra_env={"FAKE_EXIT_AGY": "1", "FAKE_DIAG_AGY": message})
    assert r.returncode == 0, r.stderr
    entry = json.loads(model_note(env_all).read_text(encoding="utf-8"))["unavailable"]["agy"]
    assert "Individual quota reached" in entry["reason"] and entry["until"] in r.stderr
    assert receipt_of(r)["failures"][0]["kind"] == "usage limit"

    later = env_all / "LATER.md"
    later.write_text("# Plan\n", encoding="utf-8")
    skipped = xr("plan", str(later), "--author-family", "claude", cwd=env_all)
    assert skipped.returncode == 0 and len(reviews(env_all, "agy")) == 1
    assert "XREVIEW-FAILED agy" in skipped.stderr and f"back {entry['until']}" in skipped.stderr
    assert receipt_of(skipped)["completed_reviewers"] == ["codex", "claude"]

    module = load("xreview", ROOT / "bin/xreview")
    assert module.update_model_note("agy", None) is None and module.read_model_note() == {}
    set_note(env_all, codex="2999-01-01T00:00:00+00:00", agy="2000-01-01T00:00:00+00:00")
    third = env_all / "THIRD.md"
    third.write_text("# Plan\n", encoding="utf-8")
    ok = xr("plan", str(third), "--author-family", "claude", cwd=env_all)
    assert ok.returncode == 0 and receipt_of(ok)["completed_reviewers"] == ["claude", "agy"]
    assert set(module.read_model_note()) == {"codex"}


def test_unknown_reset_time_is_rechecked_after_an_hour(env_all):
    r = xr("plan", str(plan(env_all)), "--author-family", "claude", cwd=env_all,
           extra_env={"FAKE_EXIT_CODEX": "1", "FAKE_DIAG_CODEX": "HTTP 429 too many requests"})
    assert r.returncode == 0 and "return time unknown" in r.stderr
    entry = json.loads(model_note(env_all).read_text(encoding="utf-8"))["unavailable"]["codex"]
    until = load("xreview", ROOT / "bin/xreview").datetime.datetime.fromisoformat(entry["until"]).timestamp()
    assert 3000 < until - time.time() < 3700 and "reset time unknown" in entry["reason"]


def test_prompt_echo_of_a_limit_message_is_not_a_usage_limit(env_all):
    p = env_all / "ECHO.md"
    p.write_text("# Plan\nYou've hit your 5-hour limit · resets 9:30pm (America/Chicago)\n", encoding="utf-8")
    r = xr("plan", str(p), "--author-family", "gemini", cwd=env_all, extra_env={"FAKE_EXIT_CODEX": "1"})
    assert r.returncode == 0 and receipt_of(r)["failures"][0]["kind"] == "failed"
    assert not model_note(env_all).exists()


def test_author_provider_out_suggests_reassigning_and_all_out_asks(env_all):
    set_note(env_all, claude="2999-01-01T00:00:00+00:00", agy="2999-01-01T00:00:00+00:00")
    r = xr("plan", str(plan(env_all)), "--author-family", "claude", cwd=env_all)
    assert r.returncode == 0 and receipt_of(r)["completed_reviewers"] == ["codex"]
    assert "suggest reassigning this work" in r.stderr
    set_note(env_all, **dict.fromkeys(("claude", "codex", "agy"), "2999-01-01T00:00:00+00:00"))
    other = env_all / "OTHER.md"
    other.write_text("# Plan\n", encoding="utf-8")
    out = xr("plan", str(other), "--author-family", "claude", cwd=env_all)
    assert out.returncode == 2 and "XREVIEW-NEXT ask-user. No reviewer can run" in out.stderr
    assert all(f"{name} (known usage limit: test limit, back 2999-01-01" in out.stderr for name in ("claude", "codex", "agy"))
    assert out.stderr.count("XREVIEW-FAILED ") == 3


@pytest.mark.parametrize("text, expected", [
    ("Resets in 128h2m57s.", "2026-12-06T08:02:57+00:00"),
    ("try again in 3 hours 5 minutes", "2026-12-01T03:05:00+00:00"),
    ("hit your 5-hour limit · resets 12:50pm (America/Chicago)", "2026-12-01T18:50:00+00:00"),
    ("resets 99:00pm (Nowhere/None)", None),
    ("too many requests", None),
])
def test_quota_reset_times(text, expected):
    if "America/Chicago" in text:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            ZoneInfo("America/Chicago")
        except ZoneInfoNotFoundError:
            pytest.skip("this Python has no time zone data")
    module = load("xreview", ROOT / "bin/xreview")
    now = module.datetime.datetime(2026, 12, 1, tzinfo=module.datetime.timezone.utc)
    reset = module.quota_reset(text, now)
    assert (reset.isoformat() if reset else None) == expected


def test_malformed_model_note_means_nobody_is_out(env_all):
    for text in ("[]", '{"unavailable": {"agy": 3, "codex": {"until": "soon"}}}', '{"unavailable": []}'):
        model_note(env_all).parent.mkdir(parents=True, exist_ok=True)
        model_note(env_all).write_text(text, encoding="utf-8")
        assert load("xreview", ROOT / "bin/xreview").read_model_note() == {}


def test_public_report_omits_the_exact_error(env):
    repo, g = make_repo(env)
    fake_gh(env, head=g("rev-parse", "HEAD").strip())
    r = xr("pr", "7", "--author-family", "codex", cwd=repo,
           extra_env={"FAKE_EXIT_CLAUDE": "1", "FAKE_DIAG_CLAUDE": "SECRET-DETAIL"})
    assert r.returncode == 0, r.stderr
    comment = (env / "posted-comment.md").read_text(encoding="utf-8")
    assert "SECRET-DETAIL" not in comment and "**Reviewer failure:** claude (failed), replaced by codex" in comment


def test_native_failure_publishes_a_native_replacement_and_watch_reports_it(env_all, native_review_spool):
    spool = native_review_spool
    args = native_review_args(spool) + ["--native-reviewer", "codex"]
    with start_review(env_all, args) as process:
        try:
            await_review_state(process, lambda: bool(spool.records()))
            first = spool.records()[0]
            assert first["reviewer"] == "claude"
            log = next((env_all / ".xreview-logs").glob("*.log"))
            watched = xr("watch", str(log), "--spool", str(spool.path), cwd=env_all)
            assert f"PENDING {first['id']} claude" in watched.stdout
            spool.claim(first["id"])
            spool.record_task(first["id"], {"taskId": "stopped"})
            spool.submit(first["id"], {"status": "failed", "body": "User rejected the execution", "taskId": "stopped"})
            await_review_state(process, lambda: len(spool.records()) == 2)
            second = next(record for record in spool.records() if record["id"] != first["id"])
            assert second["reviewer"] == "codex" and second["replaces"] == "claude"
            watched = xr("watch", str(log), "--spool", str(spool.path), cwd=env_all)
            assert "XREVIEW-FAILED claude" in watched.stdout and f"PENDING {second['id']} codex" in watched.stdout
            spool.claim(second["id"])
            spool.record_task(second["id"], {"taskId": "second"})
            spool.submit(second["id"], {"status": "completed", "body": GOOD.replace(r"\n", "\n"), "taskId": "second"})
            out, err = process.communicate(timeout=15)
            assert process.returncode == 0, err
        finally:
            if process.poll() is None:
                process.kill()
    receipt = load("xreview", ROOT / "bin/xreview").parse_receipt(out)
    assert receipt["backends"]["codex"] == "t3" and receipt["same_family_reviewers"] == ["codex"]
    ended = xr("watch", str(log), cwd=env_all)
    assert "XREVIEW-END status=completed" in ended.stdout and "keep watching" not in ended.stdout


def test_unclaimed_native_request_is_replaced_through_the_cli(env_all, native_review_spool):
    args = native_review_args(native_review_spool) + ["--native-reviewer", "codex", "--timeout", "2"]
    with start_review(env_all, args) as process:
        try:
            out, err = process.communicate(timeout=20)
        finally:
            if process.poll() is None:
                process.kill()
    assert process.returncode == 0, err
    receipt = load("xreview", ROOT / "bin/xreview").parse_receipt(out)
    assert receipt["backends"] == {"codex": "cli", "agy": "cli"}


@pytest.mark.skipif(sys.platform == "win32", reason="exercises POSIX process signals")
def test_watch_reports_a_killed_review(env_all):
    with start_review(env_all, ["--author-family", "codex"], FAKE_SLEEP="30") as process:
        await_review_state(process, lambda: bool(list((env_all / ".xreview-logs").glob("*.log"))))
        log = next((env_all / ".xreview-logs").glob("*.log"))
        await_review_state(process, lambda: "xreview pid" in log.read_text(encoding="utf-8"))
        process.kill()
        process.wait()
        watched = xr("watch", str(log), cwd=env_all)
        assert "XREVIEW-STOPPED" in watched.stdout
        subprocess.run(["pkill", "-f", str(env_all / "bin")], check=False)


def test_followup_replaces_a_reviewer_the_base_now_excludes(env_all):
    brief = env_all / "BRIEF.md"
    brief.write_text("# Handoff\n", encoding="utf-8")
    r1 = xr("handoff", str(brief), "--author-family", "claude", cwd=env_all)
    assert r1.returncode == 0 and receipt_of(r1)["completed_reviewers"] == ["codex"]
    brief.write_text("# Handoff\nEdited\n", encoding="utf-8")
    r2 = xr("handoff", str(brief), "--previous", str(saved_receipt(r1)), cwd=env_all,
            extra_env={"XREVIEW_EXCLUDE_VENDORS": "codex"})
    assert r2.returncode == 0, r2.stderr
    assert receipt_of(r2)["completed_reviewers"] == ["agy"] and "The earlier review by codex" in reviews(env_all, "agy")[0]["stdin"]


def test_model_override_cannot_turn_another_provider_into_the_authors_family(env_all):
    r = xr("plan", str(plan(env_all)), "--author-family", "claude", cwd=env_all,
           extra_env={"XREVIEW_MODEL_AGY": "claude-opus-5-5-high"})
    assert r.returncode == 0 and "ignoring XREVIEW_MODEL_AGY" in r.stderr
    assert receipt_of(r)["models"]["agy"] == "gemini-4-hydrogen-high" and not receipt_of(r)["same_family_reviewers"]


def test_watch_reports_a_stalled_task_left_by_a_completed_review(env_all, native_review_spool):
    spool = native_review_spool
    with start_review(env_all, native_review_args(spool) + ["--timeout", "2"]) as process:
        try:
            await_review_state(process, lambda: bool(spool.records()))
            spool.claim(spool.records()[0]["id"])
            out, err = process.communicate(timeout=40)
        finally:
            if process.poll() is None:
                process.kill()
    assert process.returncode == 0, err
    log = next((env_all / ".xreview-logs").glob("*.log"))
    watched = xr("watch", str(log), cwd=env_all).stdout
    assert "XREVIEW-NEXT cancel the stalled T3 task" in watched and "XREVIEW-END status=completed" in watched


def test_retry_finishes_when_one_of_two_out_of_time_reviewers_has_no_replacement(env_all, monkeypatch, capsys):
    p = plan(env_all)
    monkeypatch.chdir(env_all)
    module = load_xreview_with_fake_env(monkeypatch)
    monkeypatch.setattr(module.ReviewerBudget, "claim_fallback", lambda self: False)
    monkeypatch.setenv("FAKE_EXIT", "1")
    assert module.main(["plan", str(p), "--author-family", "gemini"]) == 2
    step = next_step(capsys.readouterr().err)
    monkeypatch.delenv("FAKE_EXIT")
    again = run_retry(step.splitlines()[1], cwd=env_all)
    assert again.returncode == 0, again.stderr
    assert receipt_of(again)["completed_reviewers"] == ["agy"] and "1-reviewer mode" in again.stdout


def test_unknown_author_is_not_replaced_until_the_family_is_given(env_all):
    p = plan(env_all)
    r = xr("plan", str(p), "--reviewer", "claude", cwd=env_all, extra_env={"FAKE_EXIT_CLAUDE": "1"})
    assert r.returncode == 2 and "--author-family <family> added" in next_step(r.stderr)
    assert not reviews(env_all, "codex") and not reviews(env_all, "agy")
    again = xr("plan", str(p), "--author-family", "codex", "--retry-failed", str(saved_receipt(r)), cwd=env_all)
    assert again.returncode == 0, again.stderr
    assert receipt_of(again)["completed_reviewers"] == ["agy"]


def test_second_choice_native_replacement_is_tracked(env_all, native_review_spool):
    spool = native_review_spool
    brief = env_all / "PLAN.md"
    brief.write_text("# Handoff\n", encoding="utf-8")
    with subprocess.Popen(
        xreview_argv("handoff", str(brief), "--author-family", "claude",
                    "--native-spool", str(spool.path), "--native-reviewer", "claude"),
        cwd=env_all, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
        env={**os.environ, "FAKE_EXIT_CODEX": "1", "FAKE_EXIT_AGY": "1"},
    ) as process:
        try:
            await_review_state(process, lambda: bool(spool.records()), timeout=12 if sys.platform == "win32" else 5)
            assert spool.records()[0]["reviewer"] == "claude"
            states = [json.loads(f.read_text(encoding="utf-8")) for f in (env_all / ".xreview-logs/xreview-cycles").glob("*.json")]
            assert any(state.get("native_spool") == str(spool.path) for state in states)
        finally:
            process.terminate()
            process.communicate(timeout=10)


def test_model_note_update_keeps_other_entries_as_written(env_all):
    note = model_note(env_all)
    write_credential(note, json.dumps({"version": 1, "extra": 1, "unavailable": {
        "agy": {"until": "2999-01-01T00:00:00Z", "reason": "x", "by": "chief"}, "codex": 3}}))
    module = load("xreview", ROOT / "bin/xreview")
    assert set(module.read_model_note()) == {"agy"}
    assert module.update_model_note("claude", {"until": "2999-01-01T00:00:00+00:00", "reason": "y"}) is None
    saved = json.loads(note.read_text(encoding="utf-8"))
    assert saved["extra"] == 1 and saved["unavailable"]["agy"]["by"] == "chief" and saved["unavailable"]["codex"] == 3


def test_unknown_author_with_a_known_outage_is_told_to_name_the_family(env_all):
    set_note(env_all, codex="2999-01-01T00:00:00+00:00")
    r = xr("plan", str(plan(env_all)), "--reviewer", "codex", cwd=env_all)
    assert r.returncode == 2 and "rerun now with --author-family <family>" in r.stderr and "ask-user" not in r.stderr
    again = xr("plan", str(env_all / "PLAN.md"), "--reviewer", "codex", "--author-family", "claude", cwd=env_all)
    assert again.returncode == 0 and receipt_of(again)["completed_reviewers"] == ["agy"]


# ---- the two-pass limit, and posting a diff pass ----

def two_passes(env, repo, g):
    """A PR whose pass 1 and follow-up are complete; returns (base, follow-up receipt)."""
    base = g("rev-parse", "main").strip()
    g("checkout", "-qb", "feature")
    for text in ("x = 2\n", "x = 3\n"):
        (repo / "a.py").write_text(text, encoding="utf-8")
        g("commit", "-qam", text)
        fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=base)
        extra = () if text == "x = 2\n" else ("--previous", str(receipt))
        result = xr("pr", "7", "--no-post", *extra, cwd=repo)
        assert result.returncode == 0 and "XREVIEW-RESET-COMMAND" not in result.stderr, result.stderr
        receipt = saved_receipt(result)
    return base, receipt


def commit(env, repo, g, base, name="a.py", text="x = 4\n"):
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text, encoding="utf-8")
    g("add", "-A"); g("commit", "-qm", f"change {name}")
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=base)


def diff_pass(env, repo, g):
    base = g("rev-parse", "main").strip()
    g("checkout", "-qb", "feature")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    g("commit", "-qam", "work")
    result = xr("diff", "--base", "main", cwd=repo)
    assert result.returncode == 0, result.stderr
    return base, saved_receipt(result)


def test_post_records_a_covering_diff_pass_as_the_prs_first_pass(env):
    repo, g = make_repo(env)
    base, receipt = diff_pass(env, repo, g)
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=base)
    posted = xr("post", str(receipt), "7", cwd=repo)
    assert posted.returncode == 0, posted.stderr
    comment = (env / "posted-comment.md").read_text(encoding="utf-8")
    assert "the PR's current head" in comment and "Progress log" not in comment and "xreview:receipt" not in comment
    twice = xr("post", str(receipt), "7", cwd=repo)
    assert twice.returncode == 1 and "already posted" in twice.stderr
    again = xr("pr", "7", "--no-post", cwd=repo)
    assert again.returncode == 1 and "Pass-1 review already completed" in again.stderr
    commit(env, repo, g, base)
    followup = xr("pr", "7", "--no-post", "--previous", str(saved_receipt(posted)), cwd=repo)
    assert followup.returncode == 0, followup.stderr
    assert receipt_of(followup)["pass_number"] == 2


def test_post_accepts_an_equal_diff_on_another_commit(env):
    repo, g = make_repo(env)
    base, receipt = diff_pass(env, repo, g)
    g("commit", "-q", "--amend", "-m", "reworded")
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=base)
    posted = xr("post", str(receipt), "7", cwd=repo)
    assert posted.returncode == 0 and "Its diff equals the PR's diff" in (env / "posted-comment.md").read_text(encoding="utf-8")


def test_post_of_an_older_pass_says_it_does_not_cover_the_head(env):
    repo, g = make_repo(env)
    base, receipt = diff_pass(env, repo, g)
    commit(env, repo, g, base)
    posted = xr("post", str(receipt), "7", cwd=repo)
    assert posted.returncode == 0 and "does not cover the PR's current head" in (env / "posted-comment.md").read_text(encoding="utf-8")
    first = xr("pr", "7", "--no-post", cwd=repo)
    assert first.returncode == 0, first.stderr


def test_failed_post_records_nothing(env):
    repo, g = make_repo(env)
    base, receipt = diff_pass(env, repo, g)
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=base, comment_exit=1)
    assert xr("post", str(receipt), "7", cwd=repo).returncode == 3
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=base)
    assert xr("post", str(receipt), "7", cwd=repo).returncode == 0


def test_post_beside_an_existing_pr_cycle_only_publishes_and_never_twice(env):
    repo, g = make_repo(env)
    base = g("rev-parse", "main").strip()
    g("checkout", "-qb", "feature")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8"); g("commit", "-qam", "work")
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=base)
    own = xr("pr", "7", "--no-post", cwd=repo)
    assert own.returncode == 0, own.stderr
    receipt = saved_receipt(xr("diff", "--base", "main", cwd=repo))
    posted = xr("post", str(receipt), "7", cwd=repo)
    assert posted.returncode == 0 and "continues separately" in (env / "posted-comment.md").read_text(encoding="utf-8")
    commit(env, repo, g, base)
    assert xr("pr", "7", "--no-post", "--previous", str(saved_receipt(own)), cwd=repo).returncode == 0
    assert xr("post", str(receipt), "7", cwd=repo).returncode == 1


def test_post_does_not_count_a_reviewer_the_pr_base_excludes(env):
    repo, g = make_repo(env)
    base, receipt = diff_pass(env, repo, g)
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=base)
    posted = xr("post", str(receipt), "7", cwd=repo, extra_env={"XREVIEW_EXCLUDE_VENDORS": "claude"})
    assert posted.returncode == 0 and "excludes claude" in (env / "posted-comment.md").read_text(encoding="utf-8")
    fresh = xr("pr", "7", "--no-post", cwd=repo)
    assert fresh.returncode == 0, fresh.stderr


def test_followup_continues_a_diff_cycle_after_a_base_merge(env):
    repo, g = make_repo(env)
    base, first = diff_pass(env, repo, g)
    g("checkout", "-q", "main")
    (repo / "other.py").write_text("y = 1\n", encoding="utf-8"); g("add", "."); g("commit", "-qm", "base")
    g("checkout", "-q", "feature"); g("merge", "-q", "--no-edit", "main")
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8"); g("commit", "-qam", "fix")
    second = xr("diff", "--base", "main", "--previous", str(first), cwd=repo)
    assert second.returncode == 0, second.stderr
    assert receipt_of(second)["pass_number"] == 2
    again = xr("diff", "--base", "main", "--previous", str(first), cwd=repo)
    assert again.returncode == 1


def test_pinned_followup_continues_after_a_base_merge(env_all):
    repo, g = make_repo(env_all)
    base = g("rev-parse", "main").strip()
    g("checkout", "-qb", "feature")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8"); g("commit", "-qam", "work")
    args = ("--author-family", "gemini", "--no-post")
    first = xr("diff", "--base", base, "--pr-head", g("rev-parse", "HEAD").strip(), *args, cwd=repo)
    assert first.returncode == 0, first.stderr
    g("checkout", "-q", "main")
    (repo / "other.py").write_text("y = 1\n", encoding="utf-8"); g("add", "."); g("commit", "-qm", "base")
    moved = g("rev-parse", "HEAD").strip()
    g("checkout", "-q", "feature"); g("merge", "-q", "--no-edit", "main")
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8"); g("commit", "-qam", "fix")
    second = xr("diff", "--base", moved, "--pr-head", g("rev-parse", "HEAD").strip(), *args,
                "--previous", str(saved_receipt(first)), cwd=repo)
    assert second.returncode == 0, second.stderr
    assert receipt_of(second)["pass_number"] == 2


def test_explicit_opencode_diff_pass_does_not_block_the_pr_pass(env):
    repo, g = make_repo(env)
    base, receipt = diff_pass(env, repo, g)
    module = load("xreview", ROOT / "bin/xreview")
    data = module.parse_receipt(receipt.read_text(encoding="utf-8"))
    data["slot"] = "opencode-extra"
    receipt.write_text(module.RECEIPT_LINE_RE.sub(lambda _: f"<!-- xreview:receipt:{json.dumps(data)} -->\n", receipt.read_text(encoding="utf-8")), encoding="utf-8")
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=base)
    assert xr("pr", "7", "--no-post", cwd=repo).returncode == 0


def test_post_timeout_reports_an_unconfirmed_comment(env):
    repo, g = make_repo(env)
    base, receipt = diff_pass(env, repo, g)
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=base)
    module = load("xreview", ROOT / "bin/xreview")

    def slow(argv):
        raise subprocess.TimeoutExpired(["gh", "pr", "comment"], 30)

    module.post_diff_pass = slow
    assert module.main(["post", str(receipt), "7"]) == 3


def test_post_cannot_cover_an_edit_moved_between_identical_blocks(env):
    repo, g = make_repo(env)
    block = "def same():\n    a = 1\n    b = 2\n    c = 3\n    return a\n\n\n"
    (repo / "blocks.py").write_text(block * 6, encoding="utf-8")
    g("add", "."); g("commit", "-qm", "blocks")
    g("checkout", "-qb", "feature")
    lines = block * 6
    (repo / "blocks.py").write_text(lines.replace("b = 2", "b = 9", 2).replace("b = 9", "b = 2", 1), encoding="utf-8"); g("commit", "-qam", "second")
    result = xr("diff", "--base", "main", cwd=repo)
    assert result.returncode == 0, result.stderr

    g("checkout", "-q", "main")
    g("commit", "--allow-empty", "-qm", "advance base")
    new_base = g("rev-parse", "HEAD").strip()
    g("checkout", "-qB", "feature", new_base)
    (repo / "blocks.py").write_text(lines.replace("b = 2", "b = 9", 4).replace("b = 9", "b = 2", 3), encoding="utf-8"); g("commit", "-qam", "fourth")
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=new_base)
    posted = xr("post", str(saved_receipt(result)), "7", cwd=repo)
    assert posted.returncode == 0, posted.stderr
    assert "does not cover the PR's current head" in (env / "posted-comment.md").read_text(encoding="utf-8")


def test_post_of_an_older_pass_is_refused_the_second_time(env):
    repo, g = make_repo(env)
    base, receipt = diff_pass(env, repo, g)
    commit(env, repo, g, base)
    assert xr("post", str(receipt), "7", cwd=repo).returncode == 0
    again = xr("post", str(receipt), "7", cwd=repo)
    assert again.returncode == 1 and "already posted" in again.stderr


def test_post_of_the_same_cycles_followup_advances_the_pr_cycle(env):
    repo, g = make_repo(env)
    base, first = diff_pass(env, repo, g)
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=base)
    assert xr("post", str(first), "7", cwd=repo).returncode == 0
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8"); g("commit", "-qam", "fix")
    second = xr("diff", "--base", "main", "--previous", str(first), cwd=repo)
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=base)
    posted = xr("post", str(saved_receipt(second)), "7", cwd=repo)
    assert posted.returncode == 0, posted.stderr
    plain = xr("pr", "7", "--no-post", cwd=repo)
    assert plain.returncode == 1 and "2-pass review limit" in plain.stderr


def test_pr_pass_asks_for_an_unposted_diff_pass_on_the_same_head(env):
    repo, g = make_repo(env)
    base, receipt = diff_pass(env, repo, g)
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=base)
    r = xr("pr", "7", "--no-post", cwd=repo)
    module = load("xreview", ROOT / "bin/xreview")
    assert r.returncode == 1 and f"xreview post {module.shell_quote(str(receipt))} 7" in r.stderr


def set_pass(repo, number, state="followup_completed"):
    path = next(p for p in (repo / ".git/info/xreview-cycles").glob("*.json"))
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "pass_number": number, "state": state}), encoding="utf-8")
    return path


def user_reset(repo, command=None):
    """Type the reset confirmation at a terminal, as the user does."""
    import pty
    leader, follower = pty.openpty()
    try:
        os.write(leader, b"reset\n")
        argv = [sys.executable, str(ROOT / "bin/xreview"), "pr", "7", "--reset-cycle"]
        if command:  # run the printed line from elsewhere, with this checkout's xreview
            argv = ["sh", "-c", f'xreview() {{ {shlex.join(argv[:2])} "$@"; }}; {command}']
        return subprocess.run(argv, cwd="/" if command else repo,
                              stdin=follower, stdout=follower, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", timeout=20)
    finally:
        os.close(leader)
        os.close(follower)


def printed_reset(result):
    lines = [line for line in result.stderr.splitlines() if line.startswith("XREVIEW-RESET-COMMAND: ")]
    assert len(lines) == 1, result.stderr
    return lines[0].partition(": ")[2]


@pytest.mark.skipif(sys.platform == "win32", reason="exercises the POSIX PTY reset flow")
def test_the_limit_prints_a_reset_command_that_works_for_a_pr(env):
    repo, g = make_repo(env)
    _, receipt = two_passes(env, repo, g)
    refused = xr("pr", "7", "--no-post", cwd=repo)
    command = printed_reset(refused)
    assert printed_reset(xr("pr", "7", "--no-post", "--retry-failed", str(receipt), cwd=repo)) == command
    assert command.startswith(f"cd {shlex.quote(str(repo))} && xreview pr https://")
    assert "reset cycle state" in user_reset(repo, command).stderr
    fresh = xr("pr", "7", "--no-post", cwd=repo)
    assert fresh.returncode == 0 and "XREVIEW-RESET-COMMAND" not in fresh.stderr, fresh.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="exercises the POSIX PTY reset flow")
def test_the_limit_prints_a_reset_command_that_works_for_a_diff(env):
    repo, g = make_repo(env)
    base, first = diff_pass(env, repo, g)
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8"); g("commit", "-qam", "fix")
    second = xr("diff", "--base", "main", "--previous", str(first), cwd=repo)
    assert second.returncode == 0 and "XREVIEW-RESET-COMMAND" not in second.stderr
    refused = xr("diff", "--base", "main", cwd=repo)
    assert refused.returncode == 1 and "rare exception" in refused.stderr
    g("checkout", "-q", "main")
    (repo / "other.py").write_text("y = 1\n", encoding="utf-8"); g("add", "."); g("commit", "-qm", "base")
    g("checkout", "-q", "feature"); g("merge", "-q", "--no-edit", "main")
    moved = xr("diff", "--base", "main", "--previous", str(first), cwd=repo)
    assert printed_reset(moved) == printed_reset(refused) and f"--base {base}" in printed_reset(moved)
    g("checkout", "-qb", "other")
    assert user_reset(repo, printed_reset(moved)).returncode == 1
    other = xr("diff", "--base", "main", "--previous", str(first), cwd=repo)
    assert "another branch" in other.stderr and "XREVIEW-RESET-COMMAND" not in other.stderr
    g("checkout", "-q", "feature")
    done = user_reset(repo, printed_reset(moved))
    assert done.returncode == 0 and "already clean" not in done.stderr, done.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="exercises the POSIX PTY reset flow")
def test_the_limit_prints_a_reset_command_that_works_for_a_plan(env, tmp_path):
    folder = tmp_path / "it's a plan"
    folder.mkdir()
    target = plan(folder)
    xr("plan", str(target), cwd=tmp_path)
    earlier = next(folder.glob("*.review-*.md"))
    target.write_text("# Plan\nDo the other thing.\n", encoding="utf-8")
    assert xr("plan", str(target), "--previous", str(earlier), cwd=tmp_path).returncode == 0
    done = user_reset(tmp_path, printed_reset(xr("plan", str(target), cwd=tmp_path)))
    assert done.returncode == 0 and "already clean" not in done.stderr, done.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="exercises the POSIX PTY reset flow")
def test_posting_an_older_pass_does_not_use_up_a_reset(env):
    repo, g = make_repo(env)
    base, first = diff_pass(env, repo, g)
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=base)
    assert xr("post", str(first), "7", cwd=repo).returncode == 0
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8"); g("commit", "-qam", "fix")
    second = saved_receipt(xr("diff", "--base", "main", "--previous", str(first), cwd=repo))
    fake_gh(env, head=g("rev-parse", "HEAD").strip(), base=base)
    reset = user_reset(repo)
    assert reset.returncode == 0, reset.stderr
    record = json.loads(next(p for p in (repo / ".git/info/xreview-cycles").glob("*.json") if "reset_at" in p.read_text(encoding="utf-8")).read_text(encoding="utf-8"))
    assert record["state"] == "none" and len(record["posted_receipts"]) == 1
    os.utime(second)  # a copied receipt has a newer file time
    posted = xr("post", str(second), "7", cwd=repo)
    assert posted.returncode == 0 and "before the user reset" in posted.stderr, posted.stderr
    fresh = xr("pr", "7", "--no-post", cwd=repo)
    assert fresh.returncode == 0 and receipt_of(fresh)["pass_number"] == 1, fresh.stderr


def test_a_retarget_starts_over_a_cycle_past_two_passes(env):
    repo, g = make_repo(env)
    base, _ = two_passes(env, repo, g)
    path = set_pass(repo, 4)
    record = json.loads(path.read_text(encoding="utf-8"))
    record["pr_review"]["base_name"] = "release"
    path.write_text(json.dumps(record), encoding="utf-8")
    fresh = xr("pr", "7", "--no-post", cwd=repo)
    assert fresh.returncode == 0 and receipt_of(fresh)["pass_number"] == 1, fresh.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="exercises the POSIX PTY reset flow")
def test_changed_code_after_two_passes_is_refused_until_the_user_resets(env):
    repo, g = make_repo(env)
    base, receipt = two_passes(env, repo, g)
    commit(env, repo, g, base)
    count = len(calls(env))
    first = receipt_of(type("R", (), {"stdout": receipt.read_text(encoding="utf-8")}))["pass1_report_path"]
    for extra in ((), ("--previous", str(receipt)), ("--previous", first), ("--retry-failed", str(receipt))):
        refused = xr("pr", "7", "--no-post", *extra, cwd=repo)
        assert refused.returncode == 1, refused.stderr
    for option in ("--further-pass", "--user-approved"):
        assert xr("pr", "7", "--no-post", "--previous", str(receipt), option, "a long enough reason", cwd=repo).returncode == 2
    agent_reset = xr("pr", "7", "--reset-cycle", cwd=repo)
    assert agent_reset.returncode == 1 and "requires an interactive user terminal" in agent_reset.stderr
    assert len(calls(env)) == count
    assert user_reset(repo).returncode == 0
    fresh = xr("pr", "7", "--no-post", cwd=repo)
    assert fresh.returncode == 0 and receipt_of(fresh)["pass_number"] == 1


@pytest.mark.parametrize("state", ["followup_completed", "followup_failed"])
def test_a_cycle_past_two_passes_under_the_old_rule_needs_a_reset(env, state):
    repo, g = make_repo(env)
    base, receipt = two_passes(env, repo, g)
    first = receipt_of(type("R", (), {"stdout": receipt.read_text(encoding="utf-8")}))["pass1_report_path"]
    module = load("xreview", ROOT / "bin/xreview")
    data = {**module.parse_receipt(receipt.read_text(encoding="utf-8")), "pass_number": 4, "status": "failed", "failed_reviewers": ["claude"]}
    receipt.write_text(module.RECEIPT_LINE_RE.sub(lambda _: f"<!-- xreview:receipt:{json.dumps(data)} -->\n", receipt.read_text(encoding="utf-8")), encoding="utf-8")
    record = set_pass(repo, 4, state)
    before, count = record.read_text(encoding="utf-8"), len(calls(env))
    for extra in ((), ("--previous", first), ("--retry-failed", str(receipt))):
        refused = xr("pr", "7", "--no-post", *extra, cwd=repo)
        assert refused.returncode == 1 and "2-pass review limit" in refused.stderr, refused.stderr
    commit(env, repo, g, base)
    moved = xr("pr", "7", "--no-post", "--previous", first, cwd=repo)
    assert moved.returncode == 1 and "2-pass review limit" in moved.stderr
    assert len(calls(env)) == count and record.read_text(encoding="utf-8") == before


def test_base_update_that_changes_the_diff_of_an_unchanged_head_uses_the_followup(env):
    repo, g = make_repo(env)
    (repo / "b.py").write_text("y = 1\n", encoding="utf-8"); g("add", "."); g("commit", "-qm", "b")
    older = g("rev-parse", "HEAD").strip()
    (repo / "b.py").write_text("y = 2\n", encoding="utf-8"); g("commit", "-qam", "newer base")
    newer = g("rev-parse", "HEAD").strip()
    g("checkout", "-qb", "feature")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8"); g("commit", "-qam", "work")
    head = g("rev-parse", "HEAD").strip()
    fake_gh(env, head=head, base=newer)
    first = xr("pr", "7", "--no-post", cwd=repo)
    same = xr("pr", "7", "--no-post", "--previous", str(saved_receipt(first)), cwd=repo)
    assert same.returncode == 1 and "covers this head" in same.stderr
    fake_gh(env, head=head, base=older)
    assert xr("pr", "7", "--no-post", cwd=repo).returncode == 1
    second = xr("pr", "7", "--no-post", "--previous", str(saved_receipt(first)), cwd=repo)
    assert second.returncode == 0, second.stderr
    assert "y = 2" in stdin_of_last_review(env)["stdin"]
    assert xr("pr", "7", "--no-post", "--previous", str(saved_receipt(first)), cwd=repo).returncode == 1


def test_diff_cycle_at_the_limit_stays_there_after_a_base_merge(env):
    repo, g = make_repo(env)
    base, first = diff_pass(env, repo, g)
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8"); g("commit", "-qam", "fix")
    second = xr("diff", "--base", "main", "--previous", str(first), cwd=repo)
    assert second.returncode == 0, second.stderr
    g("checkout", "-q", "main")
    (repo / "other.py").write_text("y = 1\n", encoding="utf-8"); g("add", "."); g("commit", "-qm", "base")
    g("checkout", "-q", "feature"); g("merge", "-q", "--no-edit", "main")
    (repo / "a.py").write_text("x = 4\n", encoding="utf-8"); g("commit", "-qam", "more")
    for receipt in (first, saved_receipt(second)):
        third = xr("diff", "--base", "main", "--previous", str(receipt), cwd=repo)
        assert third.returncode == 1 and "2-pass review limit" in third.stderr


def test_a_diff_followup_run_after_a_base_merge_still_counts_after_the_next_one(env):
    repo, g = make_repo(env)
    base, first = diff_pass(env, repo, g)
    for number in (1, 2):
        g("checkout", "-q", "main")
        (repo / "other.py").write_text(f"y = {number}\n", encoding="utf-8"); g("add", "."); g("commit", "-qm", "base")
        g("checkout", "-q", "feature"); g("merge", "-q", "--no-edit", "main")
        (repo / "a.py").write_text(f"x = {number + 2}\n", encoding="utf-8"); g("commit", "-qam", "fix")
        result = xr("diff", "--base", "main", "--previous", str(first), cwd=repo)
        assert result.returncode == number - 1, result.stderr
    assert "2-pass review limit" in result.stderr


@pytest.mark.parametrize("legacy", [False, True])
def test_saved_plan_snapshot_round_trips_literal_markers(env, legacy):
    module = load("xreview", ROOT / "bin/xreview")
    target = plan(env)
    original = f"# Plan\n{module.SNAP_CLOSE}{module.SNAP_END}\n{module.SNAP_START}\nRevise this step"
    target.write_text(original, encoding="utf-8")
    first = xr("plan", str(target), "--reviewer", "claude", "--brief", "Author's brief", cwd=env)
    assert first.returncode == 0, first.stderr
    receipt = saved_receipt(first)
    content = receipt.read_text(encoding="utf-8")
    metadata = module.parse_receipt(content)
    assert module.saved_snapshot(content)[1] == original
    prompt = stdin_of_last_review(env)["stdin"]
    nonce = re.search(r"BEGIN UNTRUSTED DATA ([0-9a-f]{32}) BRIEF", prompt)[1]
    assert f"Author's brief\n----- END UNTRUSTED DATA {nonce} BRIEF -----" in prompt
    assert f"BEGIN UNTRUSTED DATA {nonce} PLAN" in prompt
    assert metadata["snapshot_nonce"] != nonce
    if legacy:
        metadata.pop("snapshot_nonce")
        start, end = module.snapshot_markers(None)
        prefix, _, body = content.partition("\n")
        assert prefix.startswith("<!-- xreview:receipt:")
        body = body[:body.index("<!-- xreview:untrusted-data:plan-as-reviewed:")]
        legacy_snapshot = module.SNAP_OPEN.format(label="Plan") + original + module.SNAP_CLOSE
        receipt.write_text(f"<!-- xreview:receipt:{json.dumps(metadata)} -->\n{body}{start}\n{legacy_snapshot}{end}\n", encoding="utf-8")
        assert module.saved_snapshot(receipt.read_text(encoding="utf-8"))[1] == original
    target.write_text(original.replace("Revise this step", "Revised step"), encoding="utf-8")
    followup = xr("plan", str(target), "--previous", str(receipt), cwd=env)
    assert followup.returncode == 0, followup.stderr
    prompt = stdin_of_last_review(env)["stdin"]
    assert re.search(r"BEGIN UNTRUSTED DATA [0-9a-f]{32} EARLIER REVIEW", prompt)
    assert "-Revise this step\n+Revised step" in prompt


@pytest.mark.parametrize("observed, expected", [
    ("claude-opus-5-5-high", "completed"),
    (None, "failed"),
    ("claude-opus-5-5", "failed"),
    ("claude-opus-5-5-medium", "failed"),
    ("claude-opus-5-6-high", "failed"),
])
def test_native_antigravity_matches_the_requested_model_and_effort(observed, expected):
    module = load("xreview", ROOT / "bin/xreview")
    record = {
        "reviewer": "agy", "model": "claude-opus-5-5", "effort": "high",
        "result": {"status": "completed", "body": GOOD.replace(r"\n", "\n"), "executedModel": observed},
    }
    assert module.native_result(record)["status"] == expected


@pytest.mark.parametrize("phase", ["initial", "followup", "retry"])
def test_antigravity_model_family_exclusion_applies_at_dispatch(env_all, phase):
    target = plan(env_all)
    args = ("plan", str(target), "--author-family", "codex")
    model = {"XREVIEW_MODEL_AGY": "claude-opus-5-5-high"}
    if phase == "initial":
        args += ("--reviewer", "agy")
    else:
        if phase == "retry":
            set_note(env_all, claude="2999-01-01T00:00:00+00:00")
        first = xr(*args, "--reviewer", "agy", cwd=env_all,
                   extra_env={**model, "XREVIEW_EXCLUDE_VENDORS": "codex",
                              **({"FAKE_EXIT_AGY": "1"} if phase == "retry" else {})})
        if phase == "retry":
            assert first.returncode == 2, first.stderr
            args += ("--retry-failed", str(saved_receipt(first)),
                     "--retry-model", "agy=claude-opus-5-5-medium")
        else:
            assert first.returncode == 0, first.stderr
            target.write_text("# Revised plan\n", encoding="utf-8")
            args += ("--previous", str(saved_receipt(first)))
    before = len(reviews(env_all, "agy"))
    blocked = xr(*args, cwd=env_all, extra_env={**model, "XREVIEW_EXCLUDE_VENDORS": "claude,codex"})
    assert blocked.returncode == 1 and "(claude) is excluded by policy" in blocked.stderr
    assert len(reviews(env_all, "agy")) == before


def test_antigravity_and_claude_cannot_review_as_the_same_family(env_all):
    result = xr("plan", str(plan(env_all)), "--author-family", "codex", cwd=env_all,
                extra_env={"XREVIEW_MODEL_AGY": "claude-opus-5-5-high"})
    assert result.returncode == 1 and "both use the claude model family" in result.stderr
    assert not calls(env_all)


def test_child_environment_only_passes_reviewer_specific_variables(monkeypatch):
    module = load("xreview", ROOT / "bin/xreview")
    shared = {"PATH", "HOME", "USER", "LANG", "LC_ALL", "TERM", "TMPDIR", "XDG_CONFIG_HOME",
              "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS"}
    claude = {"CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR"}
    codex = {"CODEX_HOME"}
    secrets = {"GH_TOKEN", "GITHUB_TOKEN", "AWS_SECRET_ACCESS_KEY", "AZURE_OPENAI_API_KEY",
               "OPENROUTER_API_KEY", "ANTHROPIC_AUTH_TOKEN", "NODE_OPTIONS"}
    for key in shared | claude | codex | secrets:
        monkeypatch.setenv(key, "test")
    for reviewer, extra in (("agy", set()), ("opencode", set()), ("claude", claude), ("codex", codex)):
        child = module.child_env_for(reviewer)
        assert shared | extra <= child.keys()
        assert (secrets | ((claude | codex) - extra)).isdisjoint(child)


@pytest.mark.parametrize("raw", ["{", "[]", '{"state": "unknown"}'])
def test_corrupt_cycle_state_refuses_another_pass(env, raw):
    target = plan(env)
    first = xr("plan", str(target), "--reviewer", "claude", cwd=env)
    assert first.returncode == 0, first.stderr
    state = next((env / ".xreview-logs/xreview-cycles").glob("*.json"))
    state.write_text(raw, encoding="utf-8")
    second = xr("plan", str(target), "--reviewer", "claude", cwd=env)
    assert second.returncode == 1 and "cannot read cycle state" in second.stderr
    assert len(reviews(env, "claude")) == 1


def test_temporary_cycle_directory_must_be_private_and_not_a_symlink(tmp_path, monkeypatch):
    module = load("xreview", ROOT / "bin/xreview")
    monkeypatch.setattr(module.tempfile, "tempdir", str(tmp_path))
    monkeypatch.delenv("XREVIEW_LOG_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    args = module.argparse.Namespace(mode="diff")
    _, cycles = module.resolve_dirs(args)
    assert_private_directory(cycles)
    if sys.platform == "win32":
        cycles.rmdir()
        cycles.mkdir()
    else:
        cycles.chmod(0o755)
    with pytest.raises(SystemExit):
        module.resolve_dirs(args)
    cycles.rmdir()
    other = tmp_path / "other"
    other.mkdir(mode=0o700)
    if sys.platform == "win32":
        module.platform.create_directory_link(cycles.parent, cycles.name, other)
    else:
        cycles.symlink_to(other, target_is_directory=True)
    with pytest.raises(SystemExit):
        module.resolve_dirs(args)


def test_snapshot_rejects_renamed_path_collisions(tmp_path):
    module = load("xreview", ROOT / "bin/xreview")
    repo, git = make_repo(tmp_path)
    for name in ("AGENTS.md", "AGENTS.md.reviewed-data"):
        (repo / name).write_text(name, encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "add colliding files")
    parent = tmp_path / "snapshot"
    parent.mkdir()
    with pytest.raises(RuntimeError, match="snapshot path collision"):
        module.populate_sanitized_snapshot(parent, repo, commit_sha="HEAD")


@pytest.mark.parametrize("override, expected", [
    ({"XREVIEW_EFFORT_CODEX": 'high"\ninvalid'}, "invalid effort"),
    ({"XREVIEW_MODEL_CODEX": "model/flag"}, "invalid model"),
])
def test_invalid_model_and_effort_are_rejected_before_review(env, override, expected):
    result = xr("plan", str(plan(env)), "--reviewer", "codex", "--author-family", "claude", cwd=env,
                extra_env=override)
    assert result.returncode == 1 and expected in result.stderr
    assert not reviews(env, "codex")


def test_patch_digest_caps_input(tmp_path):
    module = load("xreview", ROOT / "bin/xreview")
    result = subprocess.run(xreview_argv("pr-patch-digest"), input=b"x" * (module.MAX_PATCH_BYTES + 1),
                            capture_output=True, cwd=tmp_path)
    assert result.returncode == 2 and b"patch exceeds" in result.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="checks mode 0600 and POSIX symlink refusal")
def test_opencode_config_rejects_readable_and_symlinked_credentials(tmp_path):
    module = load("xreview", ROOT / "bin/xreview")
    config = tmp_path / "opencode.json"
    config.write_text(json.dumps({"ANTHROPIC_BASE_URL": module.OPENCODE_GO_BASE_URL,
                                  "ANTHROPIC_AUTH_TOKEN": "fixture"}), encoding="utf-8")
    config.chmod(0o644)
    assert "mode 0600" in module._load_opencode_go_file(config)[2]
    config.chmod(0o600)
    assert module._load_opencode_go_file(config)[2] is None
    link = tmp_path / "link.json"
    link.symlink_to(config)
    assert module._load_opencode_go_file(link)[1] is None


def test_moved_diff_cycle_locks_the_source_before_followup(env):
    module = load("xreview", ROOT / "bin/xreview")
    repo, git = make_repo(env)
    git("checkout", "-qb", "feature")
    (repo / "a.py").write_text("x = 2\n", encoding="utf-8")
    git("commit", "-qam", "pass one")
    first = xr("diff", "--base", "main", "--reviewer", "claude", cwd=repo)
    assert first.returncode == 0, first.stderr
    source = next((repo / ".git/info/xreview-cycles").glob("*.json"))
    (source.parent / "unrelated.json").write_text("{", encoding="utf-8")
    git("branch", "-f", "main", "HEAD")
    (repo / "a.py").write_text("x = 3\n", encoding="utf-8")
    git("commit", "-qam", "follow-up")
    args = ("diff", "--base", "main", "--previous", str(saved_receipt(first)))
    lock = module.CycleLock(source.parent, source.stem)
    lock.acquire("source cycle")
    try:
        blocked = xr(*args, cwd=repo)
        assert blocked.returncode == 1 and "another xreview is currently running" in blocked.stderr
        assert "moved_to" not in json.loads(source.read_text(encoding="utf-8"))
        assert len(reviews(env, "claude")) == 1
    finally:
        lock.release()
    result = xr(*args, cwd=repo)
    assert result.returncode == 0, result.stderr
    assert json.loads(source.read_text(encoding="utf-8"))["moved_to"]


@pytest.mark.parametrize("model", ["opus[1m]", "claude-sonnet-4-6[1m]"])
def test_claude_context_selector_survives_resolution_and_receipt_retry(env, model):
    target = plan(env)
    args = ("plan", str(target), "--reviewer", "claude", "--author-family", "gemini")
    exclusions = {"XREVIEW_EXCLUDE_VENDORS": "codex"}
    first = xr(*args, "--model", model, cwd=env, extra_env={**exclusions, "FAKE_EXIT_CLAUDE": "1"})
    assert first.returncode == 2, first.stderr
    result = xr(*args, "--retry-failed", str(saved_receipt(first)), cwd=env, extra_env=exclusions)
    assert result.returncode == 0, result.stderr
    assert receipt_of(result)["models"] == {"claude": model}


@pytest.mark.skipif(sys.platform == "win32", reason="changes POSIX group mode bits")
def test_nonprivate_regular_cycle_directory_cannot_be_group_writable(env):
    target = plan(env)
    cycles = env / ".xreview-logs/xreview-cycles"
    cycles.mkdir(parents=True)
    cycles.chmod(0o770)
    blocked = xr("plan", str(target), "--reviewer", "claude", cwd=env)
    assert blocked.returncode == 1 and "writable only by its owner" in blocked.stderr
    assert not calls(env)


@pytest.mark.parametrize("case", ["stripped", "stripped_collision", "external_collision"])
def test_snapshot_keeps_selected_plan_from_a_stripped_directory(tmp_path, case):
    module = load("xreview", ROOT / "bin/xreview")
    repo, git = make_repo(tmp_path)
    collision = case.endswith("_collision")
    if collision:
        (repo / "PLAN.md").write_text("# Committed plan\n")
        git("add", "PLAN.md")
        git("commit", "-qm", "add plan")
    plan_path = (tmp_path / "external/PLAN.md" if case == "external_collision"
                 else repo / ".claude/plans/PLAN.md")
    plan_path.parent.mkdir(parents=True)
    plan_path.write_text("# Plan\n", encoding="utf-8")
    parent = tmp_path / "snapshot"
    parent.mkdir()
    try:
        if collision:
            with pytest.raises(RuntimeError, match="snapshot plan path collision"):
                module.populate_sanitized_snapshot(parent, repo, commit_sha="HEAD",
                                                   plan_file=plan_path, plan_text="# Plan\n")
            assert (parent / "workspace/PLAN.md").read_text() == "# Committed plan\n"
            return
        workspace, _ = module.populate_sanitized_snapshot(parent, repo, commit_sha="HEAD",
                                                           plan_file=plan_path, plan_text="# Plan\n")
        restored = workspace / plan_path.name
        assert restored.read_text(encoding="utf-8") == "# Plan\n"
        if sys.platform == "win32":
            with pytest.raises(PermissionError):
                restored.write_bytes(b"blocked")
            with pytest.raises(PermissionError):
                (workspace / "new").write_bytes(b"blocked")
        else:
            assert restored.stat().st_mode & 0o777 == 0o400
            assert workspace.stat().st_mode & 0o777 == 0o500
        assert not (workspace / ".claude").exists()
    finally:
        module.cleanup_snapshot(parent)


@pytest.mark.parametrize("value", ["not a number", "inf", "nan", "0", "-1", "1e100"])
def test_invalid_heartbeat_intervals_use_default(tmp_path, monkeypatch, value):
    module = load("xreview", ROOT / "bin/xreview")
    monkeypatch.setenv("XREVIEW_HEARTBEAT", value)
    progress = module.Progress("test", tmp_path / "progress", ())

    class Stop:
        def wait(self, interval):
            assert interval == 60
            return True

    with progress.f:
        progress.heartbeat(Stop())
