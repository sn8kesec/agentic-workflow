# Agentic Workflow

Agentic Workflow packages shared skills, cross-model review tools, and managed agent instructions for macOS, Linux, and Windows 11. Skills live in `plugins/my-skills/skills/<name>/`. Each supported client gets updates through its plugin or local refresh path.

| Surface | How it gets the skills and rules | When |
|---|---|---|
| claude.ai web, mobile, Desktop chat and Cowork; Claude Code (local, SSH and Jail, cloud) | skills from the `my-skills` plugin on your claude.ai account; rules in `~/.claude/CLAUDE.md` | skills a few minutes after merge (`new session` or `/reload-plugins`); rules at session start |
| Codex (Mac, Jail) | skill links in `~/.agents/skills/<name>`; rules in `~/.codex/AGENTS.md` | every session start (refresh hook) |
| Grok Build (Mac) | inherits `~/.agents/skills/<name>`, `~/.claude/CLAUDE.md` and the `~/.claude/settings.json` refresh hook automatically | every session start |
| Google Antigravity (`agy` and `Gemini.app` on Mac) | synced plugin in `~/.gemini/config/plugins/claude-skills/` (`rules/*.md` and `skills/<name>`) | every `bin/install` or `bin/refresh` run |
| OpenCode (Mac) | skill links in `~/.agents/skills/<name>`; rules in `~/.config/opencode/AGENTS.md` (or `OPENCODE_CONFIG_DIR` / `XDG_CONFIG_HOME/opencode`) | every `bin/install` or `bin/refresh` run |
| Claude Code with an API key, Bedrock, Vertex or Foundry; Codex Cloud | none | out of scope |

The plugin lives in a subfolder because claude.ai refuses a plugin that ships a top-level `bin/`. This repo's `bin/` holds tools (`xreview`, `install`, `refresh`) that aren't part of the plugin. A test enforces the layout. The account setup below supplies the plugin. A separate marketplace install in Claude Code can register duplicate skills.

## Setup, once per account (Claude)
On claude.ai, go to **Customize → Plugins → Add marketplace**, enter `sn8kesec/agentic-workflow`, and connect GitHub when asked. Turn on **Sync automatically**, then install **my-skills**. This connects Claude to the account plugin. In Claude Code, you can instead run `/plugin marketplace add sn8kesec/agentic-workflow` followed by `/plugin install my-skills@agentic-workflow`. Choose one source for the plugin. [Claude Code plugin marketplace docs](https://code.claude.com/docs/en/discover-plugins)

## Setup (once per machine)

Setup installs shared instructions and skills in your user configuration, so they apply across projects. The rules cover review, agent instructions, writing, approvals and handoffs. Your project sets the review requirements and models.

The session-start refresh fetches the latest `main` and runs the installer as you. This grants the repository maintainers the ability to update tools and settings on your machine. After setup, check out a reviewed commit in detached HEAD to stop refresh from fetching and executing newer commits. Remove the refresh hooks and any timer to turn off automatic updates on this machine. The account plugin updates separately. Turn off **Sync automatically** on claude.ai to freeze that copy.

Claude Code’s plan hook is on by default. Reviewing a plan can send its text and a snapshot of committed project files to the reviewer providers signed in on your machine. Check your project’s sharing policy before using it. To opt out before setup, clone the repo and run `~/.claude-skills/bin/install --disable-plan-review --apply`, then run setup. The switch also works after setup and persists across refreshes. Use `--enable-plan-review --apply` to restore the hook. Restart Claude Code after changing it.

`xreview pr <number>` posts its report as a comment on that pull request. Pass `--no-post` to keep the report on your machine, and check who can read the pull request before posting.

On macOS and Linux, clone the public repository over HTTPS, then run setup. The install clone uses `~/.claude-skills`. Setup checks the origin of any existing install clone before it changes files.
```sh
git clone https://github.com/sn8kesec/agentic-workflow.git ~/.claude-skills && ~/.claude-skills/bin/setup
```
A public HTTPS clone does not need a GitHub login. Run setup again to check an existing installation. To install step by step, run `~/.claude-skills/bin/install` for a dry run, then `~/.claude-skills/bin/install --apply`.
`~/.claude-skills` is the **install clone**. It lives in your home folder, so in Jail every project container shares it. Never edit it: `install` and `refresh` only run from a clean `main` that has no commits missing from `origin/main`. `install --apply` does these things:
- It links `xreview` into `~/.local/bin` and puts that folder on PATH, in `~/.profile`, `~/.bashrc`, and `~/.zshrc` on macOS or zsh.
- It writes the cross-review rule, the repository `AGENTS.md` rule, the command-approval context rule, and the pull request handoff, Chief Board, and linked-environment rules (`global/workflow-rule.md`) into `~/.claude/CLAUDE.md` and `~/.codex/AGENTS.md`. Each block has its own markers. The workflow block includes the decision rules in `global/handoff-decisions-rule.md` and the T3 access rules in `global/t3-access-rule.md`. If `CLAUDE_CONFIG_DIR` is set, it also installs the Claude rules and hook there. The default location still supplies Grok's inherited configuration.
- It writes the writing-rules skill's body (everything after its frontmatter) into the same two files, between its own markers. That makes the writing rules the default in every Claude Code, Codex and Grok Build session, not only when the skill loads. Edit the rules in `plugins/my-skills/skills/writing-rules/SKILL.md`; the next refresh copies them. Codex reads at most `project_doc_max_bytes` of instructions (32 KiB by default), and the managed rules are larger than that. When `config.toml` has no top-level `project_doc_max_bytes` and `AGENTS.md` is over 32 KiB but within 64 KiB, install adds `project_doc_max_bytes = 65536` as its first line. When you set a value yourself, install keeps it and reports a skip if `AGENTS.md` is larger.
- It links every skill into `~/.agents/skills/` for Codex, Grok Build and OpenCode. It replaces only links it made itself and removes links for deleted skills.
- When Antigravity is present on the host (`~/.gemini` or `agy` on PATH, outside Jail), it syncs `~/.gemini/config/plugins/claude-skills/` with `always_on` rule files (splitting past 24,000 bytes) and skill links.
- When OpenCode is present on the host (`~/.config/opencode` or `opencode` on PATH, outside Jail; honors absolute `OPENCODE_CONFIG_DIR` and `XDG_CONFIG_HOME`), it writes the same managed rule blocks into OpenCode's global `AGENTS.md` without touching user text. Note that OpenCode skips its `~/.claude/CLAUDE.md` fallback once its own global `AGENTS.md` exists, so any personal unmanaged notes in `~/.claude/CLAUDE.md` will not load in OpenCode unless copied over. Run `bin/install --uninstall-optional --apply` to remove the optional Antigravity and OpenCode integrations and record persistent opt-outs at `~/.gemini/config/.claude-skills-disabled` and `~/.config/opencode/.claude-skills-disabled`, or `--enable-optional --apply` to turn them back on. The uninstall also records a status-line opt-out at `~/.local/share/tui-statusline/.claude-skills-disabled` and removes managed Claude Code and Antigravity status-line settings. Remove any managed Codex or Grok Build status-line entries from their TOML configs by hand.
- It adds a session-start hook that runs `bin/refresh`, both to `~/.claude/settings.json` (merged as JSON, keeping your other hooks) and to `~/.codex/config.toml`. To check the Codex hook it needs Python 3.11 or later (`python3.11` through `python3.14` on PATH also works). On macOS's Python 3.9 with none of those, it adds the hook only after a stricter check of your `config.toml`. **Codex only runs a new hook after you trust it once, with `/hooks` in Codex.**
- It adds a Claude Code `PreToolUse` hook on `ExitPlanMode` that runs `bin/plan-review-hook` (timeout 1800 seconds). Plan mode keeps Claude to read-only actions, so the hook runs the plan's cross-review instead: the first `ExitPlanMode` call returns Pass 1 findings to Claude, the next call after a revision runs the follow-up, and the call after that reaches your approval prompt. Each review cycle reviews a copy of the plan (`xreview-plan-*.md`, which the hook verifies Git will ignore before writing) in the project's `.xreview-logs/plan-review/` (or `~/.local/state/claude-skills/plan-review/plans/` outside a git checkout), and the review receipts land next to that copy. If the hook can't complete a review, it reports the blocker and keeps the approval prompt closed. It also blocks approval if the text changes after the follow-up.
- Claude Code 2.1.332 skipped account plugins in a session with `DO_NOT_TRACK=1`. If the account download falls behind, run the installer with `--local-claude-plugin --apply`. This sets `CLAUDE_CODE_PLUGIN_DIRS` in Claude user settings (Claude Code 2.1.280 or newer). After a refresh, run `/reload-plugins` in an open Claude session. The installer records your choice in a `.claude-skills-local-plugin` file next to the active and default Claude settings files. A normal refresh restores a missing checkout path for those profiles. To return to account sync, run the installer with `--account-claude-plugin --apply` for the same profiles and restart Claude Code. This removes the marker and the managed checkout path. [Claude Code environment variables](https://code.claude.com/docs/en/env-vars)

Remove any legacy `XREVIEW_PLAN_HOOK=off` setting before re-enabling the hook. That setting blocks plan approval while the hook is active.

The installed workflow block includes `global/release-milestone-rule.md`. It sets when a release stops taking new work and points to the `release-review` skill for full reviews required by a project or user.

The workflow block also copies the body of the [clarify-and-reuse skill](plugins/my-skills/skills/clarify-and-reuse/SKILL.md). Installed agents get it at startup. It is also available as a skill through the account plugin and the local skill links.

The same block includes `global/agent-output-rule.md`. Run `~/.claude-skills/bin/agent-output prepare <project-directory> <relative-file>` before creating a file for the user. The helper uses the worktree root reported by Git, even if you call it from a subdirectory. If the folder needs an ignore rule, the helper adds `/.agent-output/` to Git's local `info/exclude`, which linked worktrees share. Preparation fails if the folder contains tracked or staged paths or the ignore rules leave the output visible to Git.

Run `check-staged <project-directory>` after staging and before committing. This is a command agents run during their workflow. The installer adds no Git hook. `git add -f`, later ignore edits, or staging in between checks can override this protection. The helper checks the state when called.

`install --apply` exits with 3 when it skipped something. The reason is printed, and it never changes a file it doesn't own. Every file it does change keeps a `<name>.claude-skills-backup` copy of what it replaced.

`bin/refresh` is what the hooks run, and you can run it by hand too.
- It fetches `main`. It tries HTTPS with your `gh` sign-in first, then SSH with prompts turned off, so a security key that needs a touch never stalls a session.
- It fast-forwards the clean install clone, then reinstalls.
- It holds a lock and has an 8-second default budget. It reports skipped updates and incomplete installs without failing the session.
- It appends one line per run to `~/.local/state/claude-skills/refresh.log`: when, what started it (`timer`, `claude-hook` or `other`), the result (such as `updated`, `repaired`, `unchanged`, `busy` or `fetch-failed`), the clone before and after, and how long it took. The log is trimmed to at most 5,000 lines when it passes 1 MB.

An install that finishes with nothing skipped writes `~/.local/state/claude-skills/installed.json`: `schemaVersion` 1, the full `commit` and `installedAt` (UTC). It names the last commit that installed completely. A partial install keeps the previous one, even though some files may already be newer, and skills and `xreview` are links into the clone, so they change with the clone. The file isn't written when the clone moves during the install. A missing, unreadable or unknown-version file means the installed commit isn't known. Plugins that claude.ai syncs are outside it.

`bin/refresh --status` answers "is this machine behind" and changes nothing. It prints the clone's commit, whether the installed files match the clone, the last log line, and how the clone compares with GitHub's `main`. It exits 1 unless everything is current, so anything the installer skips also counts.

On macOS, `bin/install --timer --apply` also runs `bin/refresh` every two minutes from launchd, so an update doesn't wait for the next session. It is off unless you ask for it. It loads a job named `com.sn8kesec.claude-skills-refresh`, and `bin/install --no-timer --apply` stops and removes it. Run `bin/install --apply` first. If Python can't start, the error is in `~/Library/Logs/claude-skills-refresh-timer.err`, and `--status` shows when that file was last written. If launchd can't start the job at all, `launchctl print gui/$UID/com.sn8kesec.claude-skills-refresh` shows its last exit code. The timer gets 12 seconds per run; sessions get 8. Rerun `bin/install --timer --apply` after an update that changes the timer's settings, such as this limit or the error file. The timer needs `gh`, and it keeps every safety check above. Rerun `--timer --apply` if you move `gh`. The installer refuses to turn the timer on while `CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `OPENCODE_CONFIG_DIR`, `XDG_CONFIG_HOME` or `CLAUDE_CODE_PLUGIN_DIRS` points somewhere launchd wouldn't see. Linux (including Jail) has no timer. `--timer` and `--no-timer` do nothing else, so they can't be combined with another mode.

## Native Windows setup

Install Git for Windows and the standard 64-bit build of CPython 3.12 with pip. Open PowerShell as your regular user. Installs from an elevated (Administrator) prompt aren't supported yet: the installer refuses to rewrite settings with a private-state error, and a follow-up PR will fix it. If `Get-Command python.exe` finds the Microsoft Store alias under `Microsoft\WindowsApps`, set `$python` to the full path of the CPython executable you installed. These commands create a fresh install clone. If that path already exists, verify its origin before updating it.

```powershell
if (-not $python) {
    $python = (Get-Command python.exe -CommandType Application -ErrorAction Stop).Source
}
$install = Join-Path $env:USERPROFILE '.claude-skills'
if (Test-Path -LiteralPath $install) { throw 'The install path already exists.' }
git clone https://github.com/sn8kesec/agentic-workflow.git $install
if ($LASTEXITCODE -ne 0) { throw 'The clone failed.' }
& $python -X utf8 (Join-Path $install 'bin\install') --apply
```

To leave Claude Code's plan-review hook disabled on the first install, run the last command with `--disable-plan-review --apply`, then run it with `--apply`. The setting persists across refreshes.

Open a new PowerShell window and run `xreview --help`. The Windows installer adds its launcher directory to your user PATH. Skill links use NTFS junctions if your account cannot create symlinks. You can refresh by running `& $python -X utf8 (Join-Path $install 'bin\refresh')` in the same window where you set those variables. Session-start refresh uses the same installer. The launchd timer is available on macOS only.

## Uninstall

1. Copy any `.claude-skills-backup` files you want to keep before you start. The installer keeps one backup per settings file and replaces it at each managed edit, including the commands in step 2. Stop the optional macOS timer with `~/.claude-skills/bin/install --no-timer --apply` if you enabled it. Remove the managed refresh SessionStart entries from Claude and Codex settings before removing any other settings, then restart those clients. Include custom config directories where you installed the hooks.
2. If you pinned the clone in detached HEAD, run `git -C ~/.claude-skills switch main` first. `--uninstall-optional` requires the clone to be on `main`. Run `~/.claude-skills/bin/install --disable-plan-review --apply` and `~/.claude-skills/bin/install --uninstall-optional --apply`. Remove the managed Codex and Grok status-line entries if you used them. Remove the plugin in the account or marketplace where you installed it. For the local plugin, remove the install clone’s plugin path from `CLAUDE_CODE_PLUGIN_DIRS` in Claude settings and remove the adjacent `.claude-skills-local-plugin` marker.
3. Remove the marked rule blocks from your agent settings and the marked PATH block from your shell files. On Windows, remove the installer's launcher directory from your user PATH if you no longer use it. Remove the installer-created `xreview.exe` from `%USERPROFILE%\.local\bin` on Windows. Remove only skill and tool links that point into the install clone. Remove a Windows junction itself and leave its target in place. Inspect `.claude-skills-backup` files before removing them, since they can hold previous user settings.
4. Remove the install clone last.

On Windows, run the installer commands in step 2 through the same CPython interpreter you used for setup:

```powershell
$install = Join-Path $env:USERPROFILE '.claude-skills'
if (-not $python) {
    $python = (Get-Command python.exe -CommandType Application -ErrorAction Stop).Source
}
& $python -X utf8 (Join-Path $install 'bin\install') --disable-plan-review --apply
& $python -X utf8 (Join-Path $install 'bin\install') --uninstall-optional --apply
```


## Cross-review
`bin/xreview` runs parallel cross-model reviews on plans, branch diffs, and PRs, and single-reviewer cross-model reviews on handoff briefs. By default plans, diffs, and PRs run two opposing model families per pass, while handoffs run one. A reviewer that fails or is known to be out is replaced in the same pass by another provider, or by a labeled same-family session when no other provider can run. Claude and Codex authors start with one reviewer when Antigravity is not installed, and single-reviewer mode is available for any target. In T3 Code, the cross-review skill checks eligibility and passes native review subagent flags (or an explicit CLI fallback reason); on other hosts, `xreview` runs subscription CLIs directly. See [the cross-review skill](plugins/my-skills/skills/cross-review/SKILL.md) for reviewer routing, commands, flags, T3 native/network-restricted workflows, and recovery steps, or run `xreview --help` for all CLI options.

Every standard subscription reviewer must be signed in with your flat-rate subscription. Reviewers run inside an owner-only, read-only snapshot (`0500`/`0400`) materialized from raw git blobs (immune to `.gitattributes` `export-ignore` and smudge filters), with `.git`, `.agent`, `.agents`, `_agent`, `_agents`, `.claude`, `.codex`, `.gemini`, `.grok`, `.cursor` and `.xreview-logs` stripped case-insensitively and repo instruction files (`AGENTS.md`, `AGENTS.override.md`, `CLAUDE.md`, `CLAUDE.local.md`, `GEMINI.md`, `GROK.md`) renamed to `*.reviewed-data` so they do not load automatically. For CLI reviewers, `xreview` strips ambient API keys and Vertex/Bedrock overrides (including `GOOGLE_APPLICATION_CREDENTIALS`), disables `useG1Credits` on `agy`, and sets `XREVIEW_CHILD=1` to block recursion (explicit OpenCode Go runs inject only their configured Go endpoint and token afterward). Non-blocking `flock` locks and cycle records in `<git-common-dir>/info/xreview-cycles/` (and `.xreview-logs/local-pr/` for pinned PR diffs) enforce one Pass-1 review and at most one `--previous` follow-up per plan, handoff, PR comparison, or branch plus merge base (a retarget starts a fresh cycle). `xreview post <receipt> <PR>` posts a completed diff-mode pass on its PR.

Configuration and exit codes:
- Exclude vendors per repo via `.xreview-config.json` (`{"exclude_vendors": ["agy"]}` on the base branch) or `XREVIEW_EXCLUDE_VENDORS`.
- Explicit OpenCode Go reviews (`--reviewer opencode --model MODEL`, default `kimi-k3.1-pro`, requires `claude` on `PATH`; accepted models are in `OPENCODE_GO_MODELS` in [`bin/xreview`](bin/xreview)) read `ANTHROPIC_BASE_URL` (must be `https://opencode.ai/inference/go/anthropic`) and `ANTHROPIC_AUTH_TOKEN` from `XREVIEW_OPENCODE_GO_CONFIG`, `~/.jail-provider-inputs/opencode-go.json` (Mac host), `/run/provider-env.json` (inside Jail), or inherited env vars, run in an isolated `CLAUDE_CONFIG_DIR`, preserve the Pass-1 model on `--previous` follow-ups unless overridden, and use a separate `opencode-extra` cycle slot without a replacement.
- Exit codes: `0` completed; `1` `xreview`-detected usage error or 2-pass limit reached; `2` review failed, PR moved, or `argparse` rejected the arguments (never means no findings); a failed run also prints `XREVIEW-NEXT` with the exact command that continues it, or `ask-user` when no reviewer could run; `3` completed but PR comment unconfirmed (report saved locally); `130`/`143` interrupted (check the receipt for finished results, and follow `XREVIEW-NEXT` if it was printed). Progress logs (ending with `XREVIEW-END status=…`) and diff/PR receipts default to `.xreview-logs/` (locally excluded from git), honor `XREVIEW_LOG_DIR`, or fall back to a temporary directory (check the path printed on stderr); final plan and handoff receipts are saved next to the file.

## Adding a skill
Ask any session to make the skill, and its **skill-publish** skill does the steps below. To do them by hand:

1. Work in a worktree made from a freshly fetched `origin/main`, on a `claude/skill-<name>` or `codex/skill-<name>` branch. Never work in the install clone.
2. Add or edit `plugins/my-skills/skills/<name>/SKILL.md`. Its frontmatter `name` must equal the folder name. Don't bump the plugin version, because sync delivers changes without a bump.
3. Run `python3 -I scripts/build.py --check`, `claude plugin validate --strict .`, `claude plugin validate --strict plugins/my-skills` and `python3 -m pytest -q`. Then open the PR and run `xreview pr N --no-post`. Ask before posting review details publicly.
4. After merge, there's nothing to upload. Claude gets the change through the account plugin, and Codex, Grok Build and Antigravity pick it up on the next refresh.

`scripts/build.py` also builds `dist/<name>.zip` for manual distribution.

## Host extras
`extras/` holds optional host tools and hooks for your own machine: macOS notifications and keep-awake, and the 4-TUI status line (`tui-statusline/` for Claude Code, Antigravity, Grok Build and Codex). `bin/install` installs the status line and keeps it updated, also in a Jail profile home where it runs. A profile that has no status line yet gets the same one as outside Jail; one that already has Jail's, or one you set yourself, keeps it, and `bin/install --uninstall-optional --apply` opts out. The Grok Build status-line installer uses `$GROK_HOME/config.toml` when `GROK_HOME` is set and `~/.grok/config.toml` otherwise. `bin/install` never turns on the other extras. See [extras/README.md](extras/README.md) for setup. They aren't part of the plugin.

## Rules
- Don't keep a personal copy in `~/.claude/skills/<name>`. A local skill takes the short name `/name` from the synced one, and the two drift apart.
- Never edit `~/.claude/skills/synced/`. Sync is one-way, and the next sync overwrites any edit there.
- Skills that are about one project belong in that project's `.claude/skills/`, not here.
- A skill with scripts only runs where its tools exist. For example, repo-hygiene needs `gh` and network access, so in chat or mobile it says it can't run.
