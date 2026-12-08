#!/usr/bin/python3
"""Keep macOS awake while the owning Claude Code process is alive."""

from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import sys


CAFFEINATE = "/usr/bin/caffeinate"
PS = "/bin/ps"


def process_info(pid: int) -> tuple[int, str]:
    result = subprocess.run(
        [PS, "-p", str(pid), "-o", "ppid=", "-o", "comm="],
        check=True,
        capture_output=True,
        text=True,
        timeout=2,
    )
    parent, command = result.stdout.strip().split(maxsplit=1)
    return int(parent), command


# What Claude Code may run a hook command through; the owning process is the first ancestor that isn't one.
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "env"}


def claude_process_id() -> int:
    """The Claude Code process that ran this hook. It isn't found by name: the native installer's executable is
    named by its version (~/.local/share/claude/versions/<n>) and an npm install runs as node. So it's the
    nearest ancestor that isn't the shell running the hook command."""
    pid = os.getppid()
    for _ in range(12):
        try:
            parent, command = process_info(pid)
        except (OSError, ValueError, subprocess.SubprocessError):
            return pid
        if Path(command).name.lstrip("-") not in SHELLS:  # a login shell shows as -zsh
            return pid
        if parent <= 1 or parent == pid:
            return pid
        pid = parent
    return pid


def main() -> int:
    if sys.platform != "darwin" or not Path(CAFFEINATE).is_file():
        return 0
    import fcntl

    command = [CAFFEINATE, "-i", "-w", str(claude_process_id())]
    lock = Path.home() / "Library/Caches/claude-skills/keep-awake.lock"
    try:
        lock.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        fd = os.open(lock, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, "w") as file:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return 0
            # Serialize the process check and launch when two hooks fire at once.
            fcntl.flock(file, fcntl.LOCK_EX)
            processes = subprocess.run(
                [PS, "-axww", "-o", "command="], check=True, capture_output=True, text=True, timeout=2,
            )
            if any(line.strip() == " ".join(command) for line in processes.stdout.splitlines()):
                return 0
            subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True,
            )
    except (OSError, subprocess.SubprocessError):
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
