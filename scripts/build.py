#!/usr/bin/env python3
"""Validate every skill in plugins/my-skills/skills/ and build one upload zip per skill in dist/.

Usage:
  build.py              validate and build dist/<name>.zip for every skill
  build.py --check      validate only (CI)
  build.py --status     show which skills differ from the copy synced from claude.ai

Each zip's top level is the skill folder itself, which is what claude.ai's
Customize > Skills > upload expects. Zips are reproducible: same files in,
same bytes out.
"""
import glob, hashlib, os, re, sys, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS, DIST = ROOT / "plugins/my-skills/skills", ROOT / "dist"
SYNCED = Path.home() / ".claude/skills/synced"
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
SKIP = {"__pycache__", ".DS_Store"}


def frontmatter(text):
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        return None
    out = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith((" ", "\t")):
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def is_link(path):
    return path.is_symlink() or (sys.platform == "win32" and path.is_junction())


def skill_entries(skill):
    if is_link(skill):
        raise ValueError(f"{skill.name}: skill directory is a symlink")
    if sys.platform == "win32":
        entries = []
        for directory, dirs, files in os.walk(skill, followlinks=False):
            dirs[:] = [name for name in dirs if name not in SKIP]
            for name in (*dirs, *files):
                if name in SKIP:
                    continue
                path = Path(directory) / name
                if is_link(path):
                    raise ValueError(f"{skill.name}: symlink or junction {path.relative_to(skill)} is not supported")
                entries.append(path)
        return sorted(entries, key=lambda path: path.relative_to(skill).parts)
    entries = sorted(p for p in skill.rglob("*") if not SKIP.intersection(p.relative_to(skill).parts))
    for path in entries:
        if is_link(path):
            raise ValueError(f"{skill.name}: symlink {path.relative_to(skill)} is not supported")
    return entries


def files(skill):
    return [path for path in skill_entries(skill) if path.is_file()]


def validate(skill):
    try:
        skill_entries(skill)
    except ValueError as e:
        return [str(e)]
    errors, md = [], skill / "SKILL.md"
    if not md.is_file():
        return [f"{skill.name}: missing SKILL.md"]
    fm = frontmatter(md.read_text(encoding="utf-8"))
    if fm is None:
        return [f"{skill.name}: SKILL.md has no --- frontmatter block"]
    name, desc = fm.get("name", ""), fm.get("description", "")
    if name != skill.name:
        errors.append(f"{skill.name}: frontmatter name {name!r} must equal the folder name")
    if not NAME_RE.match(name) or len(name) > 64:
        errors.append(f"{skill.name}: name must be lowercase letters, digits and hyphens, at most 64 characters")
    if not desc:
        errors.append(f"{skill.name}: description is required")
    elif len(desc) > 1024:
        errors.append(f"{skill.name}: description is {len(desc)} characters (limit 1024)")
    if re.search(r"[<>]", name + desc):
        errors.append(f"{skill.name}: name and description must not contain < or >")
    return errors


def build(skill):
    members = files(skill)
    DIST.mkdir(exist_ok=True)
    out = DIST / f"{skill.name}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in members:
            info = zipfile.ZipInfo(f"{skill.name}/{p.relative_to(skill).as_posix()}", (1980, 1, 1, 0, 0, 0))
            info.create_system = 3  # Store the entry's Unix permission mask on every platform.
            info.external_attr = (0o755 if p.stat().st_mode & 0o111 else 0o644) << 16
            z.writestr(info, p.read_bytes(), zipfile.ZIP_DEFLATED)
    return out


def digest(folder):
    h = hashlib.sha256()
    for p in files(folder):
        h.update(p.relative_to(folder).as_posix().encode() + b"\0" + p.read_bytes())
    return h.hexdigest()


def status(skills):
    synced = {Path(d).name: Path(d) for d in glob.glob(str(SYNCED / "*" / "*")) if Path(d, "SKILL.md").is_file()}
    if not synced:
        print(f"no synced skills found under {SYNCED} (not signed in with claude.ai here?)")
    for s in skills:
        there = synced.get(s.name)
        try:
            state = "not uploaded" if there is None else ("in sync" if digest(there) == digest(s) else "differs: upload dist/%s.zip" % s.name)
        except ValueError as e:
            state = f"could not compare synced files ({e})"
        print(f"{s.name:24} {state}")


def main(argv):
    skills = sorted(p for p in SKILLS.iterdir() if p.is_dir())
    errors = [e for s in skills for e in validate(s)]
    for e in errors:
        print("error:", e, file=sys.stderr)
    if errors:
        return 1
    if "--status" in argv:
        status(skills)
    elif "--check" not in argv:
        for s in skills:
            print("built", build(s).relative_to(ROOT))
    else:
        print(f"{len(skills)} skills valid")
    return 0


if __name__ == "__main__":
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main(sys.argv[1:]))
