"""Optional Codex footer provider using MCP over stdio."""

import json
from pathlib import Path, PurePath
import sys

if sys.platform == "win32":
    # The Windows embeddable distribution may omit the script directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from statusline import money_display, section, usage_number, usage_source


URI = "ui://tui-statusline/codex"
STATE_KEY = "com.openai/codex-statusline-state"


def clean(value, limit):
    return "".join(ch for ch in value if ch.isprintable())[:limit] if isinstance(value, str) else ""


def usage_label(state, usage):
    if usage_source() == "api":
        amount = money_display(section(usage, "cost").get("total_cost_usd"), None)
        return f"Usage · {amount} est. session" if amount else "Usage · API cost unavailable"
    limits = section(state, "account").get("rate_limits")
    buckets = limits if isinstance(limits, list) else []
    account = next((bucket for bucket in buckets if isinstance(bucket, dict) and bucket.get("limit_id") == "codex"), {})
    windows = {}
    for key in ("primary_limit", "secondary_limit"):
        window = section(account, key)
        minutes = window.get("window_minutes")
        value = usage_number(window.get("used_percent"))
        if type(minutes) is int and minutes > 0 and value is not None:
            windows[minutes] = value
    labels = {300: "5h", 10080: "7d"}
    parts = [f"{labels.get(minutes, f'{minutes}m')} {value:.0f}%" for minutes, value in sorted(windows.items())]
    return "Usage · " + (" / ".join(parts) + " used" if parts else "subscription unavailable")


def render(state):
    thread = section(state, "thread")
    model = section(thread, "model")
    model_name = clean(model.get("display_name"), 45) or "Codex"
    effort = clean(model.get("reasoning_level"), 12)
    usage = section(thread, "usage")
    context = usage_number(section(usage, "context").get("used_percentage"))
    cwd = clean(section(thread, "workspace").get("cwd"), 512)
    segments = [(model_name + (f" · {effort}" if effort else ""), "status-model")]
    if context is not None:
        segments.append((f"Context {context:.0f}%", "status-usage"))
    segments.append((usage_label(state, usage), "status-limit"))
    if cwd:
        segments.append((PurePath(cwd).name[:32] or "/", "status-path"))
    return {
        "type": "row", "props": {"gap": 2, "wrap": "wrap"},
        "children": [{"type": "text", "props": {"color": color}, "children": [label]} for label, color in segments],
    }


def dispatch(method, params):
    if method == "initialize":
        return {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {"name": "tui-statusline", "version": "1"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [{
            "name": "statusline", "title": "Compact usage footer", "inputSchema": {"type": "object", "properties": {}},
            "_meta": {"openai/ui": {"entrypoints": [{"type": "statusline", "resourceUri": URI}]}},
        }]}
    if method == "tools/call" and params.get("name") == "statusline":
        # Codex renders resources/read. The tool advertises the entrypoint in the picker.
        return {"content": [{"type": "text", "text": URI}]}
    if method == "resources/list":
        return {"resources": [{"name": "footer", "uri": URI, "mimeType": "application/json"}]}
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read" and params.get("uri") == URI:
        tree = render(section(section(params, "_meta"), STATE_KEY))
        return {"contents": [{"uri": URI, "mimeType": "application/json", "text": json.dumps(tree)}]}
    raise KeyError(method)


def main():
    for line in sys.stdin:
        reply = {"jsonrpc": "2.0", "id": None}
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or not isinstance(request.get("method"), str):
                reply["error"] = {"code": -32600, "message": "Invalid request"}
            elif "id" not in request:
                continue
            else:
                reply["id"] = request["id"]
                reply["result"] = dispatch(request["method"], request.get("params", {}))
        except json.JSONDecodeError:
            reply["error"] = {"code": -32700, "message": "Parse error"}
        except KeyError:
            reply["error"] = {"code": -32601, "message": "Method or resource not found"}
        except (TypeError, ValueError, AttributeError, OverflowError):
            reply["error"] = {"code": -32602, "message": "Invalid parameters"}
        except Exception:
            reply["error"] = {"code": -32603, "message": "Footer could not render the update"}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    if sys.platform == "win32":
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            stream.reconfigure(encoding="utf-8", errors="replace")
    main()
