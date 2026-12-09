#!/usr/bin/env python3
"""Install the standalone 4-TUI status line for Claude Code, Antigravity, Grok Build and Codex."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import uuid

SOURCE = Path(__file__).resolve().parent
WINDOWS = sys.platform == "win32"
if WINDOWS:
    _platform_path = SOURCE.parents[1] / "bin/skills_platform.py"
    platform = sys.modules.get("_claude_skills_platform")
    if platform is None or Path(platform.__file__) != _platform_path:
        _platform_spec = importlib.util.spec_from_file_location("_claude_skills_platform", _platform_path)
        platform = importlib.util.module_from_spec(_platform_spec)
        _platform_spec.loader.exec_module(platform)
        sys.modules[_platform_spec.name] = platform

FILES = ("statusline.py", "codex_statusline.py", "terminal-statusline.sh", "configuration.env.example")
LEGACY_CODEX_WIDGETS = [
    "context-used",
    "model-with-reasoning",
    "five-hour-limit",
    "weekly-limit",
    "thread-title",
    "thread-id",
    "current-dir",
    "git-branch",
]
CODEX_WIDGETS = ["model-with-reasoning", "context-used", "five-hour-limit", "weekly-limit", "project-name", "git-branch"]


def regular(path):
    """Refuse to write through a symlink or over a non-file."""
    if (platform.is_reparse(path) if WINDOWS else path.is_symlink()) or (path.exists() and not path.is_file()):
        raise SystemExit(f"{path} must be a regular file, not a symlink; move it aside, then rerun")
    return path


def replace_atomic(path, text):
    regular(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if WINDOWS and path.exists():
        fd, name = platform.stage_settings_file(path)
        tmp = Path(name)
    else:
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}")
        mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            if not WINDOWS:
                os.fchmod(stream.fileno(), mode)
            stream.write(text)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def with_newer_python(code, data, *args):
    for exe in ("python3.14", "python3.13", "python3.12", "python3.11"):
        try:
            found = platform.executable_words([exe])[0] if WINDOWS else shutil.which(exe)
        except OSError:
            continue
        if found:
            proc = subprocess.run([found, "-I", "-c", code, *args], input=data, capture_output=True, text=True)
            if proc.returncode:
                detail = proc.stderr.strip().splitlines()[-1:] or ["invalid TOML"]
                raise ValueError(detail[0])
            return json.loads(proc.stdout)
    return None


def parse_toml(text):
    try:
        import tomllib
    except ModuleNotFoundError:
        return with_newer_python(
            "import json, sys, tomllib; print(json.dumps(tomllib.loads(sys.stdin.read()), default=str))", text,
        )
    return tomllib.loads(text)


def toml_key_pattern(name):
    key = re.escape(name)
    return rf'''(?:{key}|"{key}"|'{key}')'''


def strip_toml_keys(section_lines, key_names):
    try:
        from tomllib import loads
    except ModuleNotFoundError:
        result = with_newer_python(
            "import json, runpy, sys; "
            "strip = runpy.run_path(sys.argv[1])['strip_toml_keys']; "
            "print(json.dumps(strip(*json.load(sys.stdin))))",
            json.dumps([section_lines, sorted(key_names)]), str(Path(__file__).resolve()),
        )
        if result is None:
            raise ValueError("Python 3.11+ (tomllib) is required to safely update existing TOML")
        return result
    keys = "|".join(toml_key_pattern(name) for name in sorted(key_names))
    key_re = re.compile(rf"^\s*(?:{keys})\s*=(.*)$")
    kept = []
    lines = iter(section_lines)
    for line in lines:
        match = key_re.match(line)
        if not match:
            kept.append(line)
            continue
        value = "value =" + match[1] + "\n"
        while True:
            try:
                loads(value)
                break
            except ValueError:
                continuation = next(lines, None)
                if continuation is None:
                    raise ValueError("could not parse the existing status-line value")
                value += continuation
    return kept


def upsert_toml_section_keys(text, section_header, desired_lines):
    """Insert or update key=value lines inside [section_header], handling [[...]] headers and multiline arrays."""
    lines = text.splitlines(keepends=True)
    header_re = re.compile(r"^\s*(\[\[[^\[\]]+\]\]|\[[^\[\]]+\])\s*(?:#.*)?$")
    section_pattern = r"\s*\.\s*".join(toml_key_pattern(key) for key in section_header.split("."))
    key_names = {line.split("=", 1)[0].strip() for line in desired_lines}

    sec_start, sec_end = None, len(lines)
    for idx, raw in enumerate(lines):
        m = header_re.match(raw.strip())
        if not m:
            continue
        token = m.group(1)
        is_array_table = token.startswith("[[")
        name = token[2:-2].strip() if is_array_table else token[1:-1].strip()
        if sec_start is None and not is_array_table and re.fullmatch(section_pattern, name):
            sec_start = idx
        elif sec_start is not None:
            sec_end = idx
            break

    block_lines = [line + "\n" for line in desired_lines]
    if sec_start is None:
        prefix = text.rstrip("\n") + "\n\n" if text.strip() else ""
        return prefix + f"[{section_header}]\n" + "".join(block_lines)

    body = strip_toml_keys(lines[sec_start + 1 : sec_end], key_names)
    tail_blanks = []
    while body and not body[-1].strip():
        tail_blanks.insert(0, body.pop())
    if body and not body[-1].endswith("\n"):
        body[-1] += "\n"
    new_sec = [lines[sec_start].rstrip("\n") + "\n"] + body + block_lines + tail_blanks
    if not tail_blanks and sec_end < len(lines) and lines[sec_end].strip():
        new_sec.append("\n")
    return "".join(lines[:sec_start] + new_sec + lines[sec_end:])


def is_managed_runner(cmd_str, target):
    if not isinstance(cmd_str, str) or not cmd_str.strip():
        return False
    if WINDOWS and any(platform.is_python_command(cmd_str, target / "statusline.py", "--vendor", vendor)
                       for vendor in ("agy", "claude", "grok")):
        return True
    known_scripts = {
        str((target / "terminal-statusline.sh").resolve()),
        str((Path.home() / ".local/share/tui-statusline/terminal-statusline.sh").resolve()),
        str((Path.home() / ".local/share/claude-statusline/terminal-statusline.sh").resolve()),
    }
    try:
        tokens = shlex.split(cmd_str)
    except ValueError:
        return False
    return any(str(Path(tok).expanduser().resolve()) in known_scripts for tok in tokens if "terminal-statusline.sh" in tok)


def plan_json_statusline(settings_path, wanted, target, force=False):
    regular(settings_path)
    old = settings_path.read_text(encoding="utf-8") if settings_path.exists() else ""
    try:
        data = json.loads(old) if settings_path.exists() else {}
    except ValueError:
        raise SystemExit(f"{settings_path} is not valid JSON; fix it, then rerun")
    if not isinstance(data, dict):
        raise SystemExit(f"{settings_path} is not a JSON object; fix it, then rerun")
    current = data.get("statusLine")
    if current not in (None, wanted) and not force:
        prev_cmd = current.get("command", "") if isinstance(current, dict) else ""
        if not is_managed_runner(prev_cmd, target):
            raise SystemExit(
                f"{settings_path} already has a different statusLine:\n  {json.dumps(current)}\n"
                "Rerun with --force to replace it."
            )
    data["statusLine"] = wanted
    return settings_path, old, json.dumps(data, indent=2) + "\n"


def plan_grok(config_path, command_str, target, force=False):
    old, parsed = read_toml_config(config_path)
    existing = parsed.get("ui", {}).get("status_line") if isinstance(parsed.get("ui"), dict) else None
    if isinstance(existing, dict) and existing.get("type") not in (None, "disabled", "off", "none", "hidden"):
        prev_cmd = str(existing.get("command", ""))
        wanted_dict = {"type": "command", "command": command_str}
        if existing != wanted_dict and not is_managed_runner(prev_cmd, target) and not force:
            raise SystemExit(
                f"{config_path} already configures [ui.status_line]:\n  {json.dumps(existing)}\n"
                "Rerun with --force to replace it."
            )
    return plan_toml_change(config_path, old, parsed, "ui.status_line",
                            {"type": "command", "command": command_str})


def codex_status_updates(parsed, force=False):
    tui = parsed.get("tui") if isinstance(parsed.get("tui"), dict) else {}
    if tui.get("status_line") not in (None, LEGACY_CODEX_WIDGETS, CODEX_WIDGETS) and not force:
        return None
    updates = {"status_line": CODEX_WIDGETS}
    if "status_line_use_colors" not in tui:
        updates["status_line_use_colors"] = True
    return updates


def plan_codex(config_path, force=False):
    old, parsed = read_toml_config(config_path)
    updates = codex_status_updates(parsed, force)
    if updates is None:
        raise SystemExit(
            f"{config_path} already configures [tui].status_line:\n  {json.dumps(parsed['tui']['status_line'])}\n"
            "Rerun with --force to replace it."
        )
    return plan_toml_change(config_path, old, parsed, "tui", updates)


def read_toml_config(path):
    regular(path)
    try:
        old = path.read_text(encoding="utf-8") if path.exists() else ""
    except (OSError, UnicodeError) as e:
        raise SystemExit(f"{path} couldn't be read ({e})") from None
    if not old.strip():
        return old, {}
    try:
        parsed = parse_toml(old)
    except ValueError as e:
        raise SystemExit(f"{path} is not valid TOML: {e}") from None
    if parsed is None:
        raise SystemExit(f"Python 3.11+ (tomllib) is required to safely update existing TOML in {path}")
    return old, parsed


def plan_toml_change(path, old, expected, section, updates):
    table = expected
    for key in section.split("."):
        table = table.setdefault(key, {})
        if not isinstance(table, dict):
            raise SystemExit(f"{path}: [{section}] is not a TOML table")
    table.update(updates)
    # TOML uses JSON's string and array syntax for the values written here.
    desired = [f"{key} = {json.dumps(value, ensure_ascii=False)}" for key, value in updates.items()]
    try:
        new = upsert_toml_section_keys(old, section, desired)
        checked = parse_toml(new)
    except ValueError as e:
        raise SystemExit(f"{path}: could not safely update [{section}]: {e}") from None
    if checked is not None and json.dumps(checked, sort_keys=True, default=str) != json.dumps(
        expected, sort_keys=True, default=str,
    ):
        raise SystemExit(f"{path}: updating [{section}] would change unrelated TOML settings")
    return path, old, new


def copy_bundle(target):
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target) as temp:
        for name in FILES:
            dest = regular(target / name)
            staged = Path(temp) / name
            shutil.copy2(SOURCE / name, staged)
            if name.endswith((".py", ".sh")):
                staged.chmod(0o755)
            os.replace(staged, dest)
        catalog = regular(target / "model-catalog.json")
        if not catalog.exists():
            staged = Path(temp) / catalog.name
            shutil.copy2(SOURCE / catalog.name, staged)
            try:
                os.link(staged, catalog)
            except FileExistsError:
                pass


def main(argv=None):
    home = Path.home()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--target",
        default=str(home / ".local/share/tui-statusline"),
        help="where to install the standalone statusline files (default: %(default)s)",
    )
    p.add_argument("--claude-settings", default=None, help="override ~/.claude/settings.json path")
    p.add_argument("--agy-settings", default=None, help="override ~/.gemini/antigravity-cli/settings.json path")
    p.add_argument("--grok-config", default=None, help="override ~/.grok/config.toml path")
    p.add_argument("--codex-config", default=None, help="override ~/.codex/config.toml path")
    p.add_argument(
        "--vendors",
        default="auto",
        help="comma-separated subset of claude,agy,grok,codex or 'auto' (default: auto)",
    )
    p.add_argument("--force", action="store_true", help="replace an existing status line setting")
    args = p.parse_args(argv)

    target = Path(args.target).expanduser().resolve()
    def command(vendor):
        if WINDOWS:
            return platform.python_command(target / "statusline.py", "--vendor", vendor)
        runner = shlex.quote(str(target / "terminal-statusline.sh"))
        return f"sh {runner} --vendor {vendor}"

    claude_path = Path(
        args.claude_settings
        or (Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude").expanduser() / "settings.json")
    )
    agy_path = Path(args.agy_settings or (home / ".gemini/antigravity-cli/settings.json"))
    grok_path = Path(args.grok_config or (Path(os.environ.get("GROK_HOME") or home / ".grok").expanduser() / "config.toml"))
    codex_path = Path(
        args.codex_config or (Path(os.environ.get("CODEX_HOME") or home / ".codex").expanduser() / "config.toml")
    )

    if args.vendors == "auto":
        selected = ["claude"]
        if agy_path.parent.exists() or shutil.which("agy") or args.agy_settings:
            selected.append("agy")
        if grok_path.parent.exists() or shutil.which("grok") or args.grok_config:
            selected.append("grok")
        if codex_path.parent.exists() or shutil.which("codex") or args.codex_config:
            selected.append("codex")
    else:
        selected = [v.strip() for v in args.vendors.split(",") if v.strip()]
        unknown = set(selected) - {"claude", "agy", "grok", "codex"}
        if unknown:
            raise SystemExit(f"Unknown vendor(s): {', '.join(sorted(unknown))}")

    wired, changes = [], []
    if "claude" in selected:
        changes.append(plan_json_statusline(
            claude_path,
            {"type": "command", "command": command("claude")},
            target=target,
            force=args.force,
        ))
        wired.append(f"claude ({claude_path})")
    if "agy" in selected:
        changes.append(plan_json_statusline(
            agy_path,
            {
                "type": "command",
                "command": command("agy"),
                "enabled": True,
                "stack_with_default": False,
            },
            target=target,
            force=args.force,
        ))
        wired.append(f"agy ({agy_path})")
    if "grok" in selected:
        changes.append(plan_grok(grok_path, command("grok"), target=target, force=args.force))
        wired.append(f"grok ({grok_path})")
    if "codex" in selected:
        changes.append(plan_codex(codex_path, force=args.force))
        wired.append(f"codex ({codex_path})")

    paths = [path.resolve() for path, _, _ in changes]
    if len(set(paths)) != len(paths):
        raise SystemExit("Selected vendors must use different configuration files")
    bundle_paths = [regular(target / name).resolve() for name in (*FILES, "model-catalog.json")]
    if set(paths).intersection(bundle_paths):
        raise SystemExit("A vendor configuration path overlaps the status-line bundle")
    copy_bundle(target)
    for path, old, new in changes:
        regular(path)
        if (path.read_text(encoding="utf-8") if path.exists() else "") != old:
            raise SystemExit(f"{path} changed during installation; rerun the installer")
        if old != new:
            replace_atomic(path, new)

    print(f"Installed standalone status line to {target}; configured: {', '.join(wired)}.")
    return 0


if __name__ == "__main__":
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
