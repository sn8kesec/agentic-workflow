#!/usr/bin/env python3
"""Render command-backed TUI status lines and share usage formatting with Codex."""
import argparse
import hashlib
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import re
import shutil
import ssl
import sys
import tempfile
import time
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent
try:
    CATALOG = json.loads((ROOT / "model-catalog.json").read_text(encoding="utf-8"))
except (OSError, ValueError):
    CATALOG = {"models": []}

VENDORS = {
    "claude": "CLAUDE CODE SESSION",
    "agy": "ANTIGRAVITY SESSION",
    "grok": "GROK BUILD SESSION",
}
EFFORT_LEVELS = {"none", "minimal", "low", "medium", "high", "xhigh", "max", "auto"}
GROK_MAX_LINES = 5
GROK_MAX_LINE_CHARS = 1024

RESET = "\033[0m"
SLATE_300 = "\033[38;2;203;213;225m"
SLATE_400 = "\033[38;2;148;163;184m"
SLATE_500 = "\033[38;2;100;116;139m"
SLATE_600 = "\033[38;2;71;85;105m"
EMERALD = "\033[38;2;74;222;128m"
AMBER = "\033[38;2;251;191;36m"
ROSE = "\033[38;2;251;113;133m"
CTX_PRIMARY = "\033[38;2;129;140;248m"
CTX_ACCENT = "\033[38;2;139;92;246m"
SKY = "\033[38;2;56;189;248m"
SKY_VALUE = "\033[38;2;186;230;253m"
EMPTY = "\033[38;2;75;82;95m"
ANSI_RE = re.compile(r"\033\[[0-9;]*m")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def cache_root():
    base = os.environ.get("TUI_STATUSLINE_CACHE_DIR")
    if base:
        return Path(base)
    xdg = os.environ.get("XDG_CACHE_HOME")
    return (Path(xdg) if xdg else Path.home() / ".cache") / "tui-statusline"


def claude_config_dir():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()


def usage_config():
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "tui-statusline/usage"


def usage_source():
    try:
        return "api" if usage_config().read_text(encoding="utf-8").strip() == "api" else "subscription"
    except (OSError, ValueError):
        return "subscription"


def set_usage_source(source):
    path = usage_config()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as out:
            temp = Path(out.name)
            out.write(source + "\n")
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def budget(trigger=None):
    endpoint = os.environ.get("CLAUDE_STATUS_BUDGET_URL", "").rstrip("/")
    token = os.environ.get("LITELLM_TOKEN")
    if not endpoint:
        return {"error": "API spend unavailable"}
    try:
        parsed = urllib.parse.urlsplit(endpoint)
    except ValueError:
        return {"error": "Invalid API gateway URL"}
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        return {"error": "API gateway requires HTTPS without embedded credentials"}
    if not token:
        return {"error": "API gateway token not configured"}
    key = hashlib.sha256(("v2\0" + endpoint + "\0" + token).encode()).hexdigest()
    cache_file = cache_root() / (key + ".json")
    try:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        ttl = 15 if "error" in cached else 60
        age = time.time() - cached.get("fetched_at", cache_file.stat().st_mtime)
        if trigger == "state" and "error" not in cached and age < 300:
            return cached
        if 0 <= age < ttl:
            return cached
    except (OSError, ValueError, TypeError):
        pass
    try:
        cert = os.environ.get("SSL_CERT_FILE") or os.environ.get("NODE_EXTRA_CA_CERTS")
        context = ssl.create_default_context(cafile=cert)
        opener = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPSHandler(context=context))

        def get(path):
            req = urllib.request.Request(endpoint + path, headers={"x-litellm-api-key": token})
            with opener.open(req, timeout=3) as response:
                return json.load(response)

        def report(data, scope):
            spend = numeric_spend(data.get("spend"))
            cap = numeric_spend(data.get("max_budget"))
            return {"spend": spend, "max_budget": cap, "scope": scope} if spend is not None else None

        data = section(get("/key/info"), "info")
        result = report(data, "key")
        if (result is None or result["max_budget"] is None) and isinstance(data.get("user_id"), str) and data["user_id"]:
            try:
                user = section(get("/user/info?" + urllib.parse.urlencode({"user_id": data["user_id"]})), "user_info")
                user_report = report(user, "user")
                if user_report is not None and (result is None or user_report["max_budget"] is not None):
                    result = user_report
            except (OSError, ValueError, TypeError, HTTPException):
                if result is None:
                    raise
        if result is None:
            result = {"error": "API gateway reported no spending data"}
    except (OSError, ValueError, TypeError, HTTPException):
        result = {"error": "API gateway unreachable. Check the CA certificate, authentication or VPN"}
    result["fetched_at"] = time.time()
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(dir=cache_file.parent, prefix=f".{cache_file.name}.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(result, out)
            os.replace(tmp, cache_file)
        finally:
            Path(tmp).unlink(missing_ok=True)
    except OSError:
        pass
    return result


def section(data, key):
    value = data.get(key) if isinstance(data, dict) else None
    return value if isinstance(value, dict) else {}


def pos_number(value):
    return value if nonneg_number(value) is not None and value > 0 else None


def nonneg_number(value):
    try:
        return value if type(value) in (int, float) and value >= 0 and math.isfinite(value) else None
    except OverflowError:
        return None


def usage_number(value):
    return nonneg_number(value)


def numeric_spend(value):
    try:
        return usage_number(float(value)) if type(value) in (str, int, float) else None
    except (ValueError, OverflowError):
        return None


def money_display(spend, limit):
    spend = usage_number(spend)
    if spend is None:
        return None
    cap = usage_number(limit)
    return f"${spend:.2f}" + (f" / ${cap:.2f}" if cap is not None else "")


def subscription_display(data, vendor):
    parts = []
    if vendor == "agy":
        for bucket, quota in sorted(section(data, "quota").items()):
            if not isinstance(quota, dict) or quota.get("disabled"):
                continue
            fraction = usage_number(quota.get("remaining_fraction"))
            label = re.sub(r"[^\w -]", "", bucket)[:32].replace("-", " ").strip()
            if label and fraction is not None and fraction <= 1:
                parts.append(f"{label} {(1 - fraction) * 100:.0f}% used")
    else:
        limits = section(data, "rate_limits")
        for key, label in (("five_hour", "5h"), ("seven_day", "7d")):
            pct = usage_number(section(limits, key).get("used_percentage"))
            if pct is not None and pct <= 100:
                parts.append(f"{label} {pct:.0f}% used")
    return " · ".join(parts[:2]) or "Subscription usage unavailable"


def usage_display(data, vendor):
    if usage_source() == "subscription":
        return subscription_display(data, vendor)
    spend = section(section(data, "rate_limits"), "spend_limit")
    amount = money_display(spend.get("used_usd"), spend.get("limit_usd"))
    pct = usage_number(spend.get("used_percentage"))
    if amount is not None or pct is not None:
        return "API gateway · " + (amount or f"{pct:.0f}% used")
    fallback = "API spend unavailable"
    if os.environ.get("CLAUDE_STATUS_BUDGET_URL"):
        result = budget(data.get("trigger"))
        amount = money_display(result.get("spend"), result.get("max_budget"))
        if amount:
            scope = "API key" if result.get("scope") == "key" else "Gateway user"
            return f"{scope} · {amount}"
        fallback = result.get("error", fallback)
    cost = section(data, "cost")
    amount = money_display(cost.get("total_cost_usd", cost.get("total_usd")), None)
    note = " · gateway unavailable" if os.environ.get("CLAUDE_STATUS_BUDGET_URL") else ""
    return f"Session cost · {amount}{note}" if amount else fallback


def catalog_row(model_id):
    return next(
        (
            r
            for r in CATALOG.get("models", [])
            if model_id and model_id in (str(r.get("id") or "").lower(), str(r.get("canonical") or "").lower())
        ),
        None,
    )


def format_tokens(count):
    return (f"{count / 1000:.1f}".rstrip("0").rstrip(".") + "k") if count >= 1000 else str(count)


def format_limit(limit):
    return f"{limit // 1000}k" if limit >= 1000 else str(limit)


def claude_settings():
    try:
        settings = json.loads((claude_config_dir() / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return settings if isinstance(settings, dict) else {}


def context_display(data, vendor, settings=None):
    model_id = str(section(data, "model").get("id", "")).lower().replace("[1m]", "")
    row = catalog_row(model_id)
    cw = section(data, "context_window")
    supplied_limit = pos_number(cw.get("context_window_size"))

    if vendor == "grok":
        limit = int(supplied_limit or (pos_number(row.get("inputLimit")) if row else 0)) or None
        thresh = pos_number(cw.get("auto_compact_threshold_percent"))
        compact = int(limit * thresh / 100) if (limit and thresh) else (row.get("autoCompactWindow") if row else None)
        suffix = f"; compacts at {format_limit(compact)}" if isinstance(compact, int) and compact > 0 else ""
        # Grok's live window occupancy is context_tokens (session_usage is cumulative across turns).
        live = nonneg_number(cw.get("context_tokens"))
        if live is not None and limit:
            used = int(live)
            pct = f"{used * 100 / limit:.1f}".rstrip("0").rstrip(".")
            return f"CONTEXT: {pct}% ({format_tokens(used)}/{format_limit(limit)} tokens{suffix})"
        native_pct = nonneg_number(cw.get("used_percentage"))
        if native_pct is not None:
            pct = f"{float(native_pct):.1f}".rstrip("0").rstrip(".")
            details = f"limit {format_limit(limit)}{suffix}" if limit else "live window"
            return f"CONTEXT: {pct}% ({details})"
        if not limit:
            return "CONTEXT: usage unavailable (model limit unavailable)"
        return f"CONTEXT: usage unavailable (limit {format_limit(limit)}{suffix})"

    if vendor == "agy":
        limit = int(supplied_limit or (pos_number(row.get("inputLimit")) if row else 0)) or None
        compact = row.get("autoCompactWindow") if row else None
        suffix = f"; compacts at {format_limit(compact)}" if isinstance(compact, int) and compact > 0 else ""
        usage = cw.get("current_usage")
        used = None
        if isinstance(usage, dict) and "input_tokens" in usage:
            vals = [usage.get(k, 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]
            if all(nonneg_number(v) is not None for v in vals):
                total = nonneg_number(sum(vals))
                used = int(total) if total is not None else None
        if used is None:
            live = nonneg_number(cw.get("context_tokens"))
            if live is not None:
                used = int(live)
        native_pct = nonneg_number(cw.get("used_percentage"))
        if native_pct is not None:
            pct = f"{float(native_pct):.1f}".rstrip("0").rstrip(".")
            if used is not None and limit:
                return f"CONTEXT: {pct}% ({format_tokens(used)}/{format_limit(limit)} tokens{suffix})"
            if limit:
                return f"CONTEXT: {pct}% (limit {format_limit(limit)}{suffix})"
            return f"CONTEXT: {pct}% (live window)"
        if not limit:
            return "CONTEXT: usage unavailable (model limit unavailable)"
        if used is None:
            return f"CONTEXT: usage unavailable (limit {format_limit(limit)}{suffix})"
        pct = f"{used * 100 / limit:.1f}".rstrip("0").rstrip(".")
        return f"CONTEXT: {pct}% ({format_tokens(used)}/{format_limit(limit)} tokens{suffix})"

    # vendor == "claude"
    row = row or {}
    limit = int(supplied_limit or pos_number(row.get("inputLimit")) or 0)
    native_pct = nonneg_number(cw.get("used_percentage"))
    if not limit:
        if native_pct is not None:
            return f"CONTEXT: {native_pct:g}% (live window)"
        return "CONTEXT: usage unavailable (model limit unavailable)"
    usage = cw.get("current_usage")
    compact = row.get("autoCompactWindow")
    settings = claude_settings() if settings is None else settings
    prefs = section(section(settings, "modelSettings"), row.get("canonical") or row.get("id") or model_id)
    compact = prefs.get("autoCompactWindow", compact)
    suffix = f"; compacts at {format_limit(compact)}" if isinstance(compact, int) and compact > 0 else ""
    if not isinstance(usage, dict):
        usage = {}
    values = [nonneg_number(usage.get(k, 0)) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")]
    if "input_tokens" not in usage or any(v is None for v in values):
        details = f"limit {format_limit(limit)}{suffix}"
        if native_pct is not None:
            return f"CONTEXT: {native_pct:g}% ({details})"
        return f"CONTEXT: usage unavailable ({details})"
    total = nonneg_number(sum(values))
    if total is None:
        return f"CONTEXT: usage unavailable (limit {format_limit(limit)}{suffix})"
    used = int(total)
    pct = native_pct if native_pct is not None else used * 100 / limit
    pct = f"{pct:.1f}".rstrip("0").rstrip(".")
    return f"CONTEXT: {pct}% ({format_tokens(used)}/{format_limit(limit)} tokens{suffix})"


def color(pct):
    return EMERALD if pct <= 33 else AMBER if pct <= 66 else ROSE


def bar(pct, width):
    filled = round(min(100, max(0, pct)) * width / 100)
    return color(pct) + "⛁" * filled + EMPTY + "⛁" * (width - filled) + RESET


def model_label(data):
    model = section(data, "model")
    raw_id = str(model.get("id", ""))
    model_id = raw_id.lower().replace("[1m]", "")
    row = catalog_row(model_id)
    if row and row.get("label"):
        return str(row["label"])
    display = str(model.get("display_name") or "").strip()
    if display:
        return display
    return raw_id or "unknown model"


def model_effort(data, vendor, settings=None):
    if vendor == "grok":
        lvl = str(section(data, "effort").get("level") or "").strip().lower()
        return lvl if lvl in EFFORT_LEVELS else "auto"

    if vendor == "agy":
        model = section(data, "model")
        for candidate in (model.get("effort"), section(data, "effort").get("level"), data.get("effort")):
            if isinstance(candidate, str) and candidate.strip().lower() in EFFORT_LEVELS:
                return candidate.strip().lower()
        model_id = str(model.get("id") or "").strip().lower()
        m_id = re.search(r"-(none|minimal|low|medium|high|xhigh|max)$", model_id)
        if m_id:
            return m_id.group(1)
        display = str(model.get("display_name") or "").strip()
        m_disp = re.search(r"\((none|minimal|low|medium|high|xhigh|max)\)\s*$", display, flags=re.I)
        if m_disp:
            return m_disp.group(1).lower()
        return "auto"

    for live_effort in (section(data, "effort").get("level"), data.get("effort"), section(data, "model").get("effort")):
        if isinstance(live_effort, str) and live_effort.strip().lower() in EFFORT_LEVELS:
            return live_effort.strip().lower()
    active = os.environ.get("CLAUDE_EFFORT", "").strip().lower()
    if active in EFFORT_LEVELS:
        return active
    model_id = str(section(data, "model").get("id", "")).lower().replace("[1m]", "")
    row = catalog_row(model_id)
    settings = claude_settings() if settings is None else settings
    keys = (model_id, row.get("canonical", "") if row else "")
    model_settings = section(settings, "modelSettings")
    for effort in (
        *(section(model_settings, key).get("effortLevel") for key in keys),
        settings.get("effortLevel"),
    ):
        if isinstance(effort, str) and effort.lower() in EFFORT_LEVELS:
            return effort.lower()
    return "auto"


def clamp_ansi_line(line, max_chars=GROK_MAX_LINE_CHARS):
    if len(line) <= max_chars:
        return line
    plain = ANSI_RE.sub("", line)
    room = max(1, max_chars - len(RESET) - 1)
    return plain[:room] + "…" + RESET


def detect_vendor(data, explicit):
    if explicit in VENDORS:
        return explicit
    if isinstance(data, dict) and ("schema_version" in data or isinstance(data.get("effort"), dict)):
        return "grok"
    return "claude"


def terminal_width():
    cols = os.environ.get("COLUMNS", "").strip()
    if cols.isdigit() and int(cols) > 0:
        return int(cols)
    return shutil.get_terminal_size(fallback=(120, 24)).columns


def render(data, result, width, vendor="claude"):
    vendor = detect_vendor(data, vendor)
    compact = width < 112
    bar_width = 8 if compact else 16
    jailed = os.environ.get("JAIL") == "1"
    project = "".join(ch for ch in os.environ.get("JAIL_PROJECT", "") if ch.isprintable())
    session_title = VENDORS[vendor]
    if jailed:
        header = EMERALD + "\033[1m🔒 JAIL:" + RESET + " " + SKY_VALUE + (project or "project mounted") + RESET
    else:
        header = SLATE_400 + f"• {session_title}" + RESET
    usage_line = f"⏱ {AMBER}USAGE:{RESET} {SLATE_300}{result}{RESET}"

    settings = claude_settings() if vendor == "claude" else None
    context = context_display(data, vendor, settings).removeprefix("CONTEXT: ")
    match = re.match(r"(\d+(?:\.\d+)?)% \((.*)\)", context)
    if match:
        pct = float(match[1])
        details = match[2].replace("; compacts at ", " · compact at ")
        context_line = (
            f"◉ {CTX_PRIMARY}CONTEXT:{RESET} {bar(pct, bar_width)} "
            f"{color(pct)}{match[1]}%{RESET} {SLATE_500}({details}){RESET}"
        )
    else:
        context = (
            context.replace("usage unavailable", "awaiting usage")
            .replace("model limit unavailable", "model limit unknown")
            .replace("; compacts at ", " · compact at ")
        )
        context_line = f"◉ {CTX_PRIMARY}CONTEXT:{RESET} {SLATE_400}{context}{RESET}"

    directory = section(data, "workspace").get("current_dir") or data.get("cwd") or os.getcwd()
    directory = "".join(ch for ch in str(directory) if ch.isprintable())
    directory_line = f"◇ {SKY}PWD:{RESET} {SKY_VALUE}{directory}{RESET}"

    clean_label = "".join(ch for ch in model_label(data) if ch.isprintable())
    model_line = (
        f"◌ {CTX_ACCENT}MODEL:{RESET} {SLATE_300}{clean_label}{RESET} "
        f"{SLATE_600}│{RESET} {CTX_ACCENT}EFFORT:{RESET} {SLATE_300}{model_effort(data, vendor, settings)}{RESET}"
    )

    raw_title = data.get("conversation_title") or data.get("session_name") or ""
    name = "".join(ch for ch in str(raw_title) if ch.isprintable()).strip()
    if len(name) > 80:
        name = name[:79] + "…"
    if not name:
        name = "Unnamed" if vendor in ("agy", "grok") else "Unnamed — use /rename"
    session_id = "".join(ch for ch in str(data.get("session_id") or "") if ch.isalnum())[:8]
    identity = f" [{session_id}]" if session_id else ""
    conversation_line = f"◆ {SKY}\033[1mCONVERSATION: {name}{RESET}{SLATE_400}{identity}{RESET}"

    tail = () if jailed and directory == project else (directory_line,)
    if compact:
        if vendor == "grok" and tail:
            # Grok caps status output at 5 lines; combine CONVERSATION and PWD on narrow panes.
            lines = [
                header,
                context_line,
                model_line,
                usage_line,
                f"{conversation_line} {SLATE_600}│{RESET} {directory_line}",
            ]
        else:
            lines = [header, context_line, model_line, usage_line, conversation_line, *tail]
    else:
        lines = [header, f"{context_line} {SLATE_600}│{RESET} {model_line}", usage_line, conversation_line, *tail]

    if vendor == "grok":
        lines = [clamp_ansi_line(line) for line in lines[:GROK_MAX_LINES]]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--vendor", choices=sorted(VENDORS), default=None)
    parser.add_argument("--usage", choices=("subscription", "api"), help="set the usage source for future renders")
    args, _ = parser.parse_known_args(argv)
    if args.usage:
        try:
            set_usage_source(args.usage)
        except OSError as error:
            parser.exit(1, f"Could not set status-line usage source: {error}\n")
        print(f"Status-line usage: {args.usage}")
        return 0
    try:
        data = json.load(sys.stdin)
        if not isinstance(data, dict):
            data = {}
    except (ValueError, OSError):
        data = {}
    vendor = detect_vendor(data, args.vendor)
    width = terminal_width()
    try:
        print(render(data, usage_display(data, vendor), width, vendor=vendor))
    except Exception:
        print(SLATE_400 + f"• {VENDORS[vendor]} (status line could not read this update)" + RESET)
    return 0


if __name__ == "__main__":
    if sys.platform == "win32":
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
