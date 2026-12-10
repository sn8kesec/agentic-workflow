import os
from pathlib import Path
import subprocess
import sys

import pytest


HELPER = Path(__file__).resolve().parents[1] / "bin/agent-output"


def git(directory, *args):
    return subprocess.check_output(["git", "-C", str(directory), *args], text=True).strip()


def output(*args, env=None):
    return subprocess.run([sys.executable, str(HELPER), *map(str, args)],
                          env=env, capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path):
    directory = tmp_path / "project with spaces"
    directory.mkdir()
    git(directory, "init", "-q")
    return directory


def commit(repo):
    git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.com",
        "commit", "-qm", "fixture", "--allow-empty")


def test_first_use_and_repeat_from_subdirectory(repo):
    subdir = repo / "src"
    subdir.mkdir()
    exclude = repo / ".git/info/exclude"
    exclude.write_bytes(b"# keep this comment")
    target = repo / ".agent-output/session/report.md"
    for _ in range(2):
        result = output("prepare", subdir, "session/report.md")
        assert result.returncode == 0, result.stderr
        assert Path(result.stdout.strip()) == target
        assert target.parent.is_dir()
        target.write_text("test output")
    assert exclude.read_bytes() == b"# keep this comment\n/.agent-output/\n"
    assert git(repo, "check-ignore", "--", ".agent-output/session/report.md")
    assert git(repo, "status", "--porcelain") == ""
    assert output("check-staged", repo).returncode == 0


def test_linked_worktree_uses_its_root_and_shared_exclude(repo, tmp_path):
    commit(repo)
    worktree = tmp_path / "linked"
    git(repo, "worktree", "add", "--detach", str(worktree))
    result = output("prepare", worktree, "report.md")
    assert result.returncode == 0, result.stderr
    assert Path(result.stdout.strip()) == worktree / ".agent-output/report.md"
    assert not (repo / ".agent-output").exists()
    assert (repo / ".git/info/exclude").read_bytes().splitlines().count(b"/.agent-output/") == 1
    assert git(repo, "check-ignore", "--", ".agent-output/report.md")


@pytest.mark.parametrize("state", ["staged", "tracked", "staged removal"])
def test_tracked_and_staged_outputs_stop_preparation(repo, state):
    existing = repo / ".agent-output/old.md"
    existing.parent.mkdir()
    existing.write_text("old")
    git(repo, "add", ".agent-output/old.md")
    if state != "staged":
        commit(repo)
    if state == "staged removal":
        git(repo, "rm", ".agent-output/old.md")
    assert output("check-staged", repo).returncode == 1
    result = output("prepare", repo, "new/report.md")
    assert result.returncode == 1
    assert "tracked or staged" in result.stderr
    assert not (existing.parent / "new").exists()


def test_higher_priority_negation_stops_preparation(repo):
    (repo / ".gitignore").write_text("!/.agent-output/\n")
    result = output("prepare", repo, "report.md")
    assert result.returncode == 1
    assert "does not ignore" in result.stderr
    assert not (repo / ".agent-output").exists()
    assert (repo / ".gitignore").read_text() == "!/.agent-output/\n"


def test_differently_cased_index_path_stops_preparation(repo):
    existing = repo / ".Agent-Output/report.md"
    existing.parent.mkdir()
    existing.write_text("tracked case variant")
    git(repo, "add", ".Agent-Output/report.md")
    result = output("prepare", repo, "report.md")
    assert result.returncode == 1
    assert "tracked or staged" in result.stderr


def test_non_git_project_and_invalid_paths(tmp_path):
    result = output("prepare", tmp_path, "report.md")
    assert result.returncode == 0, result.stderr
    assert Path(result.stdout.strip()) == tmp_path / ".agent-output/report.md"
    assert output("prepare", tmp_path, "../outside.md").returncode == 1
    assert output("check-staged", tmp_path).returncode == 0


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows drive and root parsing")
@pytest.mark.parametrize("relative", [r"\outside.md", "/outside.md", "D:outside.md"])
def test_non_git_project_rejects_windows_rooted_and_drive_relative_paths(tmp_path, relative):
    result = output("prepare", tmp_path, relative)
    assert result.returncode == 1
    assert "relative to the output directory" in result.stderr
    assert not (tmp_path / ".agent-output").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="requires a Windows junction")
def test_refuses_a_junction_added_after_output_path_validation(tmp_path, monkeypatch, capsys):
    import runpy
    from windows_test_support import create_junction

    main = runpy.run_path(str(HELPER))["main"]
    output_path = main.__globals__["output_path"]
    outside = tmp_path / "outside"
    outside.mkdir()

    def redirect_after_validation(root, relative):
        target = output_path(root, relative)
        create_junction(root / ".agent-output", outside)
        return target

    monkeypatch.setitem(main.__globals__, "output_path", redirect_after_validation)
    monkeypatch.setattr(sys, "argv", [str(HELPER), "prepare", str(tmp_path), "session/report.md"])
    assert main() == 1
    assert "unexpected Windows filesystem object" in capsys.readouterr().err
    assert not (outside / "session").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_symlink_and_git_index_override_stop_preparation(repo, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (repo / ".agent-output").symlink_to(outside, target_is_directory=True)
    assert output("prepare", repo, "report.md").returncode == 1
    assert list(outside.iterdir()) == []
    result = output("check-staged", repo, env={**os.environ, "GIT_INDEX_FILE": str(tmp_path / "alternate")})
    assert result.returncode == 1
    assert "Git environment overrides" in result.stderr


def test_hardlinked_output_stops_preparation(repo):
    source = repo / "source.md"
    source.write_text("source text")
    git(repo, "add", "source.md")
    target = repo / ".agent-output/report.md"
    target.parent.mkdir()
    os.link(source, target)
    result = output("prepare", repo, "report.md")
    assert result.returncode == 1
    assert "single link" in result.stderr
    assert source.read_text() == "source text"


def test_git_config_overrides_cannot_redirect_the_exclude_file(repo, tmp_path):
    ignore = tmp_path / "ignore"
    ignore.write_text("/.agent-output/\n")
    global_config = tmp_path / "global"
    global_config.write_text(f"[core]\nexcludesFile = {ignore}\n")
    env = {**os.environ, "GIT_CONFIG_GLOBAL": str(global_config),
           "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.excludesFile",
           "GIT_CONFIG_VALUE_0": str(ignore),
           "GIT_CONFIG_PARAMETERS": f"'core.excludesFile={ignore}'"}
    result = output("prepare", repo, "report.md", env=env)
    assert result.returncode == 0, result.stderr
    assert b"/.agent-output/" in (repo / ".git/info/exclude").read_bytes()
