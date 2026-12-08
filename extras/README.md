# Host extras

Optional Claude Code hooks for your own machine. Except the status line (below), nothing turns them on: they aren't part of the plugin, and `bin/install` and `bin/refresh` never add them to your settings. To turn one on, merge its `claude-settings.fragment.json` into `~/.claude/settings.json` (or `$CLAUDE_CONFIG_DIR/settings.json`). Add each entry to the event's existing list; don't replace hooks you already have. The fragment runs the scripts from the install clone, `~/.claude-skills`, so `bin/refresh` keeps them current.

Use the notification and keep-awake hooks on the macOS host. The status-line installer also runs in container profiles.

## macOS hooks (`macos-hooks/`)
- `local_notification.py` shows a macOS notification when Claude Code needs your approval (`PermissionRequest`) or finishes its turn (`Stop`). The text is fixed; it never includes prompt, tool or project content.
- `keep_awake.py` runs at session start and keeps the Mac awake (`caffeinate -i`) for as long as that Claude Code process runs. It takes that process to be the nearest one above the hook that isn't a shell, so it works for native, Homebrew and npm installs.

Both do nothing off macOS, and both run with macOS's own `/usr/bin/python3`.

## Standalone 4-TUI status line (`tui-statusline/`)
`tui-statusline/` installs a self-contained status line into `~/.local/share/tui-statusline/` for Claude Code, Google Antigravity (`agy`), Grok Build (`grok`) and Codex (`[tui].status_line`), with no dependency on Jail. `bin/install` does this for you and refreshes the copy on every update; it leaves a status line you chose yourself alone. To run it by hand (for example with `--force`):
```sh
python3 ~/.claude-skills/extras/tui-statusline/install.py
```
See [tui-statusline/README.md](tui-statusline/README.md) for vendor details and flags.

## Desktop agent helpers (`desktop-agent-helpers/`)

Optional Toad ACP launchers, an OpenCode refresh wrapper, and examples for configuring both apps. See the [desktop setup notes](desktop-agent-helpers/README.md).
