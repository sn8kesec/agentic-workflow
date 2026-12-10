import sys
import importlib.util, io, zipfile
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build", ROOT / "scripts/build.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


def make(tmp_path, name, fm):
    d = tmp_path / name
    d.mkdir()
    (d / "SKILL.md").write_text(fm, encoding="utf-8")
    return d


def test_repo_skills_are_valid():
    skills = [p for p in (ROOT / "plugins/my-skills/skills").iterdir() if p.is_dir()]
    assert skills
    assert [e for s in skills for e in build.validate(s)] == []


@pytest.mark.parametrize("fm,needle", [
    ("no frontmatter", "frontmatter"),
    ("---\nname: other\ndescription: x\n---\n", "folder name"),
    ("---\nname: good\n---\n", "description is required"),
    ("---\nname: good\ndescription: " + "x" * 1025 + "\n---\n", "limit 1024"),
    ("---\nname: good\ndescription: uses <tags>\n---\n", "< or >"),
])
def test_invalid_skills_are_reported(tmp_path, fm, needle):
    assert any(needle in e for e in build.validate(make(tmp_path, "good", fm)))


def test_zip_top_level_is_the_skill_folder_and_is_reproducible(tmp_path, monkeypatch):
    s = make(tmp_path, "demo", "---\nname: demo\ndescription: d\n---\n")
    (s / "scripts").mkdir()
    (s / "scripts/run.py").write_text("print(1)\n", encoding="utf-8")
    (s / "__pycache__").mkdir()
    (s / "__pycache__/x.pyc").write_bytes(b"junk")
    monkeypatch.setattr(build, "DIST", tmp_path / "dist")
    first = build.build(s).read_bytes()
    assert build.build(s).read_bytes() == first
    names = zipfile.ZipFile(io.BytesIO(first)).namelist()
    assert names == ["demo/SKILL.md", "demo/scripts/run.py"]


@pytest.mark.skipif(sys.platform == "win32", reason="requires symlink creation without Windows privileges")
def test_builder_rejects_symlinks_before_opening_the_zip(tmp_path, monkeypatch):
    skill = make(tmp_path, "demo", "---\nname: demo\ndescription: d\n---\n")
    outside = tmp_path / "outside.md"
    outside.write_text("outside the skill", encoding="utf-8")
    (skill / "reference.md").symlink_to(outside)
    dest = tmp_path / "dist"
    monkeypatch.setattr(build, "DIST", dest)
    assert any("symlink reference.md" in error for error in build.validate(skill))
    with pytest.raises(ValueError, match="symlink reference.md"):
        build.build(skill)
    assert not dest.exists()


def test_plugin_folder_ships_nothing_claude_ai_refuses():
    """claude.ai rejects a plugin with a top-level bin/; the repo's tools must stay outside the plugin."""
    import json
    market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
    plugin_dir = (ROOT / market["plugins"][0]["source"]).resolve()
    assert plugin_dir != ROOT.resolve() and plugin_dir.is_relative_to(ROOT.resolve())
    assert not (plugin_dir / "bin").exists()
    assert (plugin_dir / ".claude-plugin/plugin.json").is_file() and (plugin_dir / "skills").is_dir()
