#!/usr/bin/python3
"""Fixed local notifications; never include prompt, tool or project content."""
import json
import subprocess
import sys


def main():
    if sys.platform != "darwin":
        return
    try:
        data = json.load(sys.stdin)
    except (ValueError, OSError):
        return
    event = data.get("hook_event_name") if isinstance(data, dict) else None
    if not isinstance(event, str):
        return
    message = {"PermissionRequest": "Claude Code needs your approval.",
               "Stop": "Claude Code has completed its turn."}.get(event)
    if message:
        subprocess.run(["/usr/bin/osascript", "-e",
                        f'display notification "{message}" with title "Claude Code"'],
                       timeout=10, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
