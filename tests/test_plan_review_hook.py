import json, os, subprocess, sys
from pathlib import Path

import pytest
from conftest import profile_env
from windows_test_support import create_junction, write_executable

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "bin/plan-review-hook"

STUB = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
log = Path(os.environ["STUB_LOG"])
with log.open("a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "backend": os.environ.get("XREVIEW_BACKEND")}) + "\n")
if os.environ.get("STUB_CHECKPOINT"):
    print("xreview: saved checkpoint /tmp/x-checkpoint.md", file=sys.stderr)
    sys.exit(0)
if os.environ.get("STUB_FAIL"):
    print("XREVIEW-FAILED codex: boom", file=sys.stderr)
    if os.environ.get("STUB_FAILED_RECEIPT"):
        print(f"xreview: saved receipt {sys.argv[2]}.failed.md", file=sys.stderr)
    sys.exit(2)
plan = Path(sys.argv[2])
seen = Path(os.environ["STUB_LOG"] + ".seen")
done = seen.read_text().splitlines() if seen.exists() else []
if "--previous" not in sys.argv and "--retry-failed" not in sys.argv and str(plan) in done:
    print("xreview: plan cycle limit reached for this file", file=sys.stderr)
    sys.exit(1)
seen.write_text("\n".join(done + [str(plan)]))
n = sum(1 for _ in log.open())
receipt = plan.with_name(f"{plan.stem}.review-{n}-codex.md")
receipt.write_text("report")
print(f"## Important\n- finding {n}")
print(f"xreview: saved receipt {receipt}", file=sys.stderr)
'''


def setup(tmp_path, monkeypatch=None, fail=False):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    if sys.platform == "win32":
        (bindir / HOOK.name).write_bytes(HOOK.read_bytes())
        (bindir / "skills_platform.py").write_bytes((HOOK.parent / "skills_platform.py").read_bytes())
        (bindir / "xreview").write_text(STUB, encoding="utf-8")
    else:
        write_executable(bindir / "xreview", STUB)
    env = {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}", "STUB_LOG": str(tmp_path / "calls.log"),
           "XDG_STATE_HOME": str(tmp_path / "state")}
    env.update(profile_env(tmp_path / "home"))
    env.pop("XREVIEW_CHILD", None)
    env.pop("XREVIEW_PLAN_HOOK", None)
    if fail:
        env["STUB_FAIL"] = "1"
    plan = tmp_path / "plans/plan.md"
    plan.parent.mkdir(exist_ok=True)
    plan.write_text("# Ship the widget\n\nStep 1.\n", encoding="utf-8")
    return env, plan


def hook_path(env):
    if sys.platform == "win32":
        return Path(env["STUB_LOG"]).parent / "bin" / HOOK.name
    return HOOK


def call(env, plan, tool="ExitPlanMode"):
    payload = {"tool_name": tool, "tool_input": {"plan": plan.read_text(encoding="utf-8"), "planFilePath": str(plan)},
               "cwd": str(plan.parent), "session_id": "s1", "permission_mode": "plan"}
    out = subprocess.run([sys.executable, str(hook_path(env))], input=json.dumps(payload), env=env,
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)["hookSpecificOutput"] if out.stdout.strip() else None


def calls(env):
    p = Path(env["STUB_LOG"])
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def test_pass1_blocks_then_followup_blocks_then_plan_goes_to_user(tmp_path):
    env, plan = setup(tmp_path)
    first = call(env, plan)
    assert first["permissionDecision"] == "deny" and "Pass 1" in first["permissionDecisionReason"]
    assert "finding 1" in first["permissionDecisionReason"]
    reviewed = Path(calls(env)[0]["argv"][1])
    assert reviewed.name.endswith("-c1.md") and reviewed.read_text(encoding="utf-8") == plan.read_text(encoding="utf-8")
    assert calls(env)[0]["argv"][2:4] == ["--author-family", "claude"]
    assert str(plan) in first["permissionDecisionReason"]
    assert calls(env)[0]["backend"] == "cli" and "--previous" not in calls(env)[0]["argv"]
    plan.write_text(plan.read_text(encoding="utf-8") + "Step 2, from the review.\n", encoding="utf-8")
    second = call(env, plan)
    assert second["permissionDecision"] == "deny" and "follow-up" in second["permissionDecisionReason"]
    argv = calls(env)[1]["argv"]
    assert argv[1] == str(reviewed) and "Step 2" in reviewed.read_text(encoding="utf-8")
    assert argv[argv.index("--previous") + 1].endswith("-c1.review-1-codex.md")
    reviewed_text = plan.read_text(encoding="utf-8")
    plan.write_text(reviewed_text + "Small fix (unreviewed).\n", encoding="utf-8")
    assert call(env, plan)["permissionDecision"] == "deny"
    assert len(calls(env)) == 3
    assert calls(env)[2]["argv"][1].endswith("-c2.md")
    assert call(env, plan) is None  # goes to the user's approval prompt
    assert call(env, plan) is None and len(calls(env)) == 3


def test_unchanged_plan_after_pass1_skips_the_followup(tmp_path):
    env, plan = setup(tmp_path)
    assert call(env, plan)["permissionDecision"] == "deny"
    assert call(env, plan) is None and len(calls(env)) == 1


def test_plan_changed_after_the_user_saw_it_starts_a_new_review(tmp_path):
    env, plan = setup(tmp_path)
    call(env, plan)
    assert call(env, plan) is None  # unchanged: shown to the user
    plan.write_text("# A different plan\n", encoding="utf-8")
    assert call(env, plan)["permissionDecision"] == "deny" and len(calls(env)) == 2
    assert calls(env)[1]["argv"][1].endswith("-c2.md")  # a new file, so xreview allows a new cycle


def test_failed_review_blocks_the_plan_until_a_review_succeeds(tmp_path):
    env, plan = setup(tmp_path, fail=True)
    out = call(env, plan)
    assert out["permissionDecision"] == "deny" and "boom" in out["permissionDecisionReason"]
    assert call(env, plan)["permissionDecision"] == "deny"
    del env["STUB_FAIL"]
    assert "Pass 1" in call(env, plan)["permissionDecisionReason"]
    assert call(env, plan) is None


def test_other_tools_opt_out_and_reviewer_children_are_ignored(tmp_path):
    env, plan = setup(tmp_path)
    assert call(env, plan, tool="Bash") is None
    assert call({**env, "XREVIEW_PLAN_HOOK": "off"}, plan)["permissionDecision"] == "deny"
    assert call({**env, "XREVIEW_CHILD": "1"}, plan) is None
    marker = Path(env["HOME"]) / ".local/state/claude-skills/plan-review-disabled"
    marker.parent.mkdir(parents=True)
    marker.write_bytes(b"disabled by bin/install --disable-plan-review\n")
    assert call(env, plan) is None
    assert calls(env) == []


@pytest.mark.parametrize("followup", [False, True])
def test_failed_receipt_retries_the_same_copy(tmp_path, followup):
    env, plan = setup(tmp_path)
    if followup:
        assert call(env, plan)["permissionDecision"] == "deny"
        plan.write_text("# Revised widget plan\n", encoding="utf-8")
    failed_env = {**env, "STUB_FAIL": "1", "STUB_FAILED_RECEIPT": "1"}
    assert call(failed_env, plan)["permissionDecision"] == "deny"
    failed_copy = calls(env)[-1]["argv"][1]
    copy_path = Path(failed_copy)
    copy_path.unlink()
    copy_path.mkdir()
    assert "could not write the plan copy" in call(env, plan)["permissionDecisionReason"]
    copy_path.rmdir()
    assert call({**env, "STUB_FAIL": "1"}, plan)["permissionDecision"] == "deny"
    assert call(env, plan)["permissionDecision"] == "deny"
    argv = calls(env)[-1]["argv"]
    assert argv[1] == failed_copy
    assert argv[argv.index("--retry-failed") + 1] == f"{failed_copy}.failed.md"
    assert "--previous" not in argv
    assert call(env, plan) is None


def test_edit_after_failed_receipt_starts_a_new_review(tmp_path):
    env, plan = setup(tmp_path)
    failed_env = {**env, "STUB_FAIL": "1", "STUB_FAILED_RECEIPT": "1"}
    assert call(failed_env, plan)["permissionDecision"] == "deny"
    plan.write_text("# Revised widget plan\n", encoding="utf-8")
    assert call(env, plan)["permissionDecision"] == "deny"
    argv = calls(env)[-1]["argv"]
    assert argv[1].endswith("-c2.md") and "--retry-failed" not in argv


@pytest.mark.skipif(sys.platform == "win32", reason="exercises direct POSIX flock interoperability")
def test_locked_review_cannot_be_overwritten(tmp_path):
    import fcntl
    env, plan = setup(tmp_path)
    assert call(env, plan)["permissionDecision"] == "deny"
    lock_path = next((tmp_path / "state/claude-skills/plan-review").glob("*.lock"))
    plan.write_text("# Changed proposal\n", encoding="utf-8")
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = call(env, plan)
    assert result["permissionDecision"] == "deny"
    assert "already running" in result["permissionDecisionReason"]
    assert len(calls(env)) == 1


def test_plan_text_without_a_file_is_reviewed_from_a_copy(tmp_path):
    env, plan = setup(tmp_path)
    payload = {"tool_name": "ExitPlanMode", "tool_input": {"plan": "# Inline plan\n"}, "session_id": "abc"}
    out = subprocess.run([sys.executable, str(hook_path(env))], input=json.dumps(payload), env=env,
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    assert json.loads(out.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert calls(env)[0]["argv"][1].endswith("-c1.md")


def test_plan_copy_goes_in_the_project_checkout_for_reviewer_context(tmp_path):
    env, plan = setup(tmp_path)
    repo = tmp_path / "project"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    payload = {"tool_name": "ExitPlanMode", "tool_input": {"plan": plan.read_text(encoding="utf-8"), "planFilePath": str(plan)},
               "cwd": str(repo), "session_id": "s1"}
    subprocess.run([sys.executable, str(hook_path(env))], input=json.dumps(payload), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                   timeout=30, check=True)
    reviewed = Path(calls(env)[0]["argv"][1])
    assert reviewed.parent.resolve() == (repo / ".xreview-logs/plan-review").resolve()
    assert "--pass-timeout" in calls(env)[0]["argv"]


def test_plan_and_receipt_stay_out_of_git_with_an_external_log_dir(tmp_path):
    env, plan = setup(tmp_path)
    subprocess.run(["git", "init", "-q", str(plan.parent)], check=True)
    subprocess.run(["git", "-C", str(plan.parent), "add", "plan.md"], check=True)
    env["XREVIEW_LOG_DIR"] = str(tmp_path / "external-logs")
    assert "Pass 1" in call(env, plan)["permissionDecisionReason"]
    copy = Path(calls(env)[0]["argv"][1])
    assert copy.is_file() and list(copy.parent.glob("*.review-*.md"))
    result = subprocess.run(["git", "-C", str(plan.parent), "ls-files", "--others", "--exclude-standard"],
                            check=True, capture_output=True, text=True)
    assert result.stdout == ""


def test_a_run_without_a_receipt_blocks_approval(tmp_path):
    env, plan = setup(tmp_path)
    out = call({**env, "STUB_CHECKPOINT": "1"}, plan)
    assert out["permissionDecision"] == "deny"



def test_unwritable_copy_dir_blocks_approval(tmp_path):
    env, plan = setup(tmp_path)
    blocked = tmp_path / "state/claude-skills/plan-review/plans"
    if sys.platform == "win32":
        import runpy
        runpy.run_path(str(ROOT / "bin/skills_platform.py"))["private_mkdir"](blocked.parent)
    else:
        blocked.parent.mkdir(parents=True)
    blocked.write_text("a file where the folder should be", encoding="utf-8")
    out = call(env, plan)
    assert out["permissionDecision"] == "deny" and "could not write the plan copy" in out["permissionDecisionReason"]
    assert calls(env) == []


def test_a_cycle_from_before_copies_starts_over_and_copies_are_named_for_the_ignore_rule(tmp_path):
    env, plan = setup(tmp_path)
    call(env, plan)
    state_file = next((tmp_path / "state/claude-skills/plan-review").glob("*.json"))
    old = json.loads(state_file.read_text(encoding="utf-8"))
    old.pop("copy")
    state_file.write_text(json.dumps(old), encoding="utf-8")
    plan.write_text(plan.read_text(encoding="utf-8") + "revised\n", encoding="utf-8")
    assert call(env, plan)["permissionDecision"] == "deny"
    second = Path(calls(env)[1]["argv"][1])
    assert "--previous" not in calls(env)[1]["argv"] and second.name.startswith("xreview-plan-")
    assert second.name.endswith("-c2.md")


@pytest.mark.parametrize("blocked", [
    pytest.param("file", marks=pytest.mark.skipif(sys.platform == "win32", reason="requires file symlinks")),
    "parent", "ancestor", "hardlink",
])
def test_refuses_to_write_through_unsafe_plan_copy_paths(tmp_path, blocked):
    env, plan = setup(tmp_path)
    subprocess.run(["git", "init", "-q", str(plan.parent)], check=True)
    assert call(env, plan)["permissionDecision"] == "deny"
    copy = Path(calls(env)[0]["argv"][1])
    sentinel = tmp_path / "sentinel"
    sentinel.write_text("keep this", encoding="utf-8")
    copy.unlink()
    if blocked == "file":
        copy.symlink_to(sentinel)
    elif blocked == "hardlink":
        os.link(sentinel, copy)
    else:
        directory = copy.parent if blocked == "parent" else copy.parent.parent
        outside = tmp_path / "outside"
        directory.rename(outside)
        (outside / copy.relative_to(directory)).write_text("keep this too", encoding="utf-8")
        if sys.platform == "win32":
            create_junction(directory, outside)
        else:
            directory.symlink_to(outside, target_is_directory=True)
    plan.write_text("# Revised plan\n", encoding="utf-8")
    result = call(env, plan)
    assert "could not write the plan copy" in result["permissionDecisionReason"]
    assert sentinel.read_text(encoding="utf-8") == "keep this" and len(calls(env)) == 1
    if blocked in ("parent", "ancestor"):
        assert copy.read_text(encoding="utf-8") == "keep this too"


def test_relative_state_home_is_ignored_and_git_dir_is_stripped(tmp_path):
    env, plan = setup(tmp_path)
    repo = tmp_path / "actual"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "init", "-q", str(plan.parent)], check=True)
    env.update(XDG_STATE_HOME="relative", GIT_DIR=str(repo / ".git"), GIT_WORK_TREE=str(repo))
    assert call(env, plan)["permissionDecision"] == "deny"
    copy = Path(calls(env)[0]["argv"][1])
    assert copy.is_relative_to(plan.parent / ".xreview-logs")
    assert not (plan.parent / "relative").exists()
    assert (Path(env["HOME"]) / ".local/state/claude-skills/plan-review").is_dir()


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_configured_state_base_can_be_a_symlink(tmp_path):
    env, plan = setup(tmp_path)
    actual = tmp_path / "actual-state"
    alias = Path(env["XDG_STATE_HOME"])
    actual.mkdir()
    alias.symlink_to(actual, target_is_directory=True)
    assert "Pass 1" in call(env, plan)["permissionDecisionReason"]
    assert Path(calls(env)[0]["argv"][1]).is_relative_to(actual.resolve())


@pytest.mark.skipif(sys.platform != "win32", reason="checks Windows plan-copy ACL and local Git exclusion")
def test_default_windows_state_accepts_junctioned_profile(tmp_path):
    env, plan = setup(tmp_path)
    home = tmp_path / "physical-home"
    home.mkdir()
    create_junction(tmp_path / "home", home)
    env.pop("XDG_STATE_HOME")
    assert "Pass 1" in call(env, plan)["permissionDecisionReason"]
    assert Path(calls(env)[0]["argv"][1]).is_relative_to(home / ".local/state")


@pytest.mark.skipif(sys.platform != "win32", reason="checks Windows plan-copy ACL and local Git exclusion")
def test_first_windows_plan_copy_and_receipt_are_locally_ignored(tmp_path):
    env, plan = setup(tmp_path)
    subprocess.run(["git", "init", "-q", str(tmp_path)], env=env, check=True)
    decision = call(env, plan)
    assert decision["permissionDecision"] == "deny"
    copy = Path(calls(env)[0]["argv"][1])
    receipt = copy.with_name(copy.stem + ".review-1-codex.md")
    assert copy.is_file() and receipt.is_file()
    status = subprocess.run(
        ["git", "-C", str(tmp_path), "check-ignore", "-q", "--", copy.relative_to(tmp_path).as_posix()],
        env=env,
    )
    assert status.returncode == 0
    status = subprocess.run(
        ["git", "-C", str(tmp_path), "check-ignore", "-q", "--", receipt.relative_to(tmp_path).as_posix()],
        env=env,
    )
    assert status.returncode == 0


@pytest.mark.parametrize("failing_flag", ["--git-path", "check-ignore"])
def test_windows_git_timeout_blocks_with_deny_instead_of_nonzero_exit(tmp_path, monkeypatch, failing_flag):
    import importlib.machinery
    import importlib.util

    loader = importlib.machinery.SourceFileLoader("plan_review_hook_test", str(HOOK))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    hook = importlib.util.module_from_spec(spec)
    loader.exec_module(hook)

    repo = tmp_path / "repo"
    repo.mkdir()
    exclude = repo / ".git/info/exclude"
    exclude.parent.mkdir(parents=True)
    exclude.write_bytes(b"")

    def fake_run(cmd, *args, **kwargs):
        if "--show-toplevel" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=str(repo) + "\n", stderr="")
        if failing_flag in cmd:
            raise subprocess.TimeoutExpired(cmd, 30)
        if "--git-path" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=str(exclude) + "\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    if sys.platform != "win32":
        monkeypatch.setattr(hook.platform, "executable_words", lambda words, env=None: words, raising=False)
    monkeypatch.setattr(hook.platform, "WINDOWS", True)
    monkeypatch.setattr(hook.platform, "append_git_excludes", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(hook.platform, "private_mkdir", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(hook.subprocess, "run", fake_run)

    with pytest.raises(OSError, match="timed out"):
        hook.copy_dir(str(repo))

    def raise_timeout():
        raise subprocess.TimeoutExpired(["git"], 30)

    decisions = []
    monkeypatch.setattr(hook, "main", raise_timeout)
    monkeypatch.setattr(hook, "deny", lambda reason: decisions.append(reason))
    hook.entrypoint()
    assert decisions and "timed out" in decisions[0]
