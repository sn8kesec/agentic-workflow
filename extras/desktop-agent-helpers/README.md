# Desktop agent helpers

These optional files collect the Toad ACP launchers and OpenCode helpers used on the desktop.

## Shell launchers

Source `launchers.zsh` from your zsh startup file. It removes any alias named `opencode` or `toad-*` launcher name before defining its functions, because such an alias would stop the file from loading and would shadow the function. Source it after the line that defines the alias, and remove older function definitions of the same names if you have them.

Use `toad-claude`, `toad-codex`, `toad-agy`, `toad-grok`, or `toad-opencode`. The first argument is the project directory (default: the current directory). Any further arguments, and a first argument that starts with `-`, go to `toad acp` unchanged. Each launcher needs Toad and the corresponding provider CLI or ACP adapter on your path.

`toad-opencode` and the `opencode` wrapper call the skills refresh script if it exists, which can take up to its time budget (8 seconds by default). The wrapper skips the refresh when `-h`, `--help`, `-v`, `--version` or `--completions` appears before any `--`, and for the subcommands `debug`, `auth`, `models`, `stats`, `plugin`, `mcp`, `service`, `upgrade`, `update`, `uninstall`, `reload`, `api`, `session`, `machine` and `pair`. Source the file only on machines where you want this behavior.

## App configuration

Review `toad.example.json` and `opencode/opencode.example.jsonc` before incorporating settings into your existing app configuration. `toad.example.json` holds personal preferences (theme, launcher list); change them to taste. The OpenCode example uses the local v2 configuration format. Check the format against your installed version and keep existing project MCP settings where you need them.

The OpenCode permission rules are a guardrail. OpenCode allows every action by default, so the example asks before any shell command it does not list, denies `gh pr merge`, merge calls through `gh api`, force pushes and reads of `.env` and `.ssh` files, and allows four read-only `git status` and `git diff` forms. Test and build commands ask, because they run repository code with the shell's access; allow them per project where you trust the code. A command written in a form no pattern matches still only asks, and an approved shell command can read a secret or call the merge API. Use branch protection and token scopes to enforce access.

To use the review commands, copy the four Markdown files under `opencode/commands/` into your OpenCode commands directory. They require `xreview` on your path and the `cross-review` skill, which tells the agent which backend flags to pass inside T3 Code. PR reviews require an authenticated `gh` session and signed-in reviewer CLIs. The PR command asks before posting the review as a PR comment and can run with `--no-post`.
