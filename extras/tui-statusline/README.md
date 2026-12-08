# Standalone 4-TUI status line (`tui-statusline/`)

Self-contained status line for **Claude Code**, **Google Antigravity (`agy`)**, **xAI Grok Build (`grok`)**, and **OpenAI Codex (`codex`)**. It installs directly to `~/.local/share/tui-statusline/` with no dependency on `jail` being installed or running, while still showing `🔒 JAIL: <project>` automatically whenever `JAIL=1` is set inside a container.

```text
• CLAUDE CODE SESSION
◉ CONTEXT: ⛁⛁⛁⛁⛁⛁⛁⛁⛁⛁⛁⛁⛁⛁⛁⛁ 32.5% (65k/200k tokens) │ ◌ MODEL: Opus 5.5 │ EFFORT: high
⏱ USAGE: 5h 24% used · 7d 41% used
◆ CONVERSATION: compose fix [abcd1234]
◇ PWD: /Users/you/src/app
```

## Install

```sh
python3 ~/.claude-skills/extras/tui-statusline/install.py
```

`install.py` copies the renderers, `terminal-statusline.sh`, `configuration.env.example` and `model-catalog.json` (preserving an existing catalog) into `~/.local/share/tui-statusline/` and updates the TUIs present on your machine:

1. **Claude Code (`~/.claude/settings.json`)**: sets `statusLine` to `sh ~/.local/share/tui-statusline/terminal-statusline.sh --vendor claude`.
2. **Antigravity CLI (`~/.gemini/antigravity-cli/settings.json`)**: sets `statusLine` with `enabled: true`, `stack_with_default: false` and `--vendor agy`, reading `agy`'s live `context_window` and model effort without reading `~/.claude/settings.json`.
3. **Grok Build (`~/.grok/config.toml`)**: sets `[ui.status_line]` (`type = "command"`, `--vendor grok`), reading live window occupancy from `context_window.context_tokens` and `effort.level`, reading `COLUMNS` for width, and merging `CONVERSATION` and `PWD` onto line 5 below 112 columns so output stays within Grok's 5-line / 1,024-character limit.
4. **Codex CLI (`~/.codex/config.toml`)**: uses model and reasoning, context, the two native subscription limits, project name and branch. The installer upgrades the old default list and keeps custom lists and existing theme color preferences. [Codex 0.172 status-line item IDs](https://github.com/openai/codex/blob/rust-v0.172.0/codex-rs/skills/src/assets/samples/create-statusline/references/statusline.d.ts)

Pass `--vendors claude,agy` to configure a subset, `--target DIR` to install elsewhere, or `--force` to replace a custom status line you set by hand.

## Switch the usage source

The `USAGE` row defaults to subscription quotas. Claude Code reports its 5-hour and 7-day windows after the first eligible response. Antigravity reports available quota buckets. Grok Build does not provide subscription quotas in its status-line payload, so the row reports them as unavailable.

Switch to API spending with this command. Run it with `--usage subscription` to switch back. The choice persists across sessions in `~/.config/tui-statusline/usage` (or `$XDG_CONFIG_HOME/tui-statusline/usage`).

```sh
sh ~/.local/share/tui-statusline/terminal-statusline.sh --usage api
```

API mode shows gateway spend against a cap when available, or the reported session cost. To use a LiteLLM gateway, set `CLAUDE_STATUS_BUDGET_URL` (HTTPS, without embedded credentials) and `LITELLM_TOKEN` in the TUI's environment. When the key has no cap, the renderer can show the gateway user's spend and cap. It verifies TLS, refuses redirects and caches replies. Subscription mode makes no gateway requests. See `configuration.env.example`.

### Optional custom Codex footer

The built-in Codex footer uses Codex's own fixed fields. For the rendered `Usage` label and the shared toggle, use the experimental custom footer in Codex CLI 0.171 or later. Enable **Custom status line** in `/experimental`, restart Codex, and register the provider on the local app-server host. [Codex custom status-line setup and protocol](https://github.com/openai/codex/blob/rust-v0.172.0/codex-rs/skills/src/assets/samples/create-statusline/SKILL.md)

```sh
codex mcp add tui-statusline -- python3 -u ~/.local/share/tui-statusline/codex_statusline.py
```

Start a new conversation and select **Compact usage footer** under `/statusline` → **Choose a status line provider**. The footer uses the terminal theme and wraps the model, context, usage and project as groups. API mode shows Codex's estimated session cost when available. The Codex provider reads the displayed thread's telemetry and makes no gateway requests. Switch back to the built-in footer from `/statusline`.
