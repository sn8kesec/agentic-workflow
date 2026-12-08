---
name: skill-publish
description: Create or change one of the user's personal skills by opening a reviewed PR to the user's authorized skills repository, never by writing into ~/.claude/skills or ~/.codex/skills. Use whenever the user asks any session to make, add, edit, rename or delete a skill, or to "turn this into a skill".
---

# Publish a skill

Confirm the user's authorized skills repository before editing. In Agentic Workflow and its forks, skills live under `plugins/my-skills/skills/<name>/`. After a PR merges, they sync automatically to every Claude surface (through the `my-skills` plugin on the account), to Codex, Grok Build, and OpenCode (through `~/.agents/skills` links), and to Antigravity (through `~/.gemini/config/plugins/claude-skills`, updated by `bin/install` and `bin/refresh`). So the only way to add or change a skill is a PR. Never write into `~/.claude/skills`, `~/.codex/skills`, `~/.agents/skills`, `~/.gemini/config/plugins/claude-skills` or `~/.claude-skills`.

## Where you are decides the path

- **Claude Code, Codex, Antigravity, Grok Build, or OpenCode with git, `gh` and the reviewers signed in** (Mac, Jail, Desktop SSH, or a Remote Control session started from the phone): do every step below.
- **Claude Code cloud:** `gh pr` doesn't work there (GraphQL is blocked), and `xreview` can't run because Codex isn't signed in. Do steps 1–3, opening the PR with `gh api repos/<owner>/<repo>/pulls -f title=… -f head=<branch> -f base=main -f body=… -F draft=true`, then add the `needs-cross-review` label. Leave the PR as a draft. Tell the user a local session has to finish steps 4–5.
- **claude.ai chat or mobile chat with no git:** write the whole skill and give it to the user as an artifact, or as one block containing every file. Suggest opening a Remote Control session, or a Claude Code session in the user's skills checkout, and pasting it in.

## Steps

1. **A fresh worktree. Never use the install clone.** From any clone of the repo (or a fresh `git clone` of the user's authorized skills repository), fetch, then run `git worktree add -b claude/skill-<name> <tmp dir> origin/main`. Use `codex/skill-<name>` in Codex, `gemini/skill-<name>` in Antigravity, and `grok/skill-<name>` in Grok Build. Inside Jail, fetch over HTTPS: `git -c url.https://github.com/.insteadOf=git@github.com: fetch`.
   - In OpenCode, choose `--author-family` from the model this session runs: Claude uses `claude`, GPT uses `codex`, Gemini uses `gemini`, and Grok uses `grok`. Use the matching branch prefix from step 1 (`claude/` for Claude). If the model belongs to none of these families, ask the user before starting the workflow.
2. **Write the skill** in `plugins/my-skills/skills/<name>/SKILL.md`, plus any `scripts/` it needs.
   - The frontmatter `name` must match the folder name.
   - The `description` says what it does and when to use it, in 1024 characters or fewer.
   - The skill must work on every surface it claims to support. If it needs `gh`, network access or a repo, say what it should do when those are missing.
   - When adding, renaming, or deleting a skill, update the positive and negative cases in `tests/skill_triggers.json`.
   - Don't bump `version` in `plugin.json`. Sync delivers changes without a bump.
3. **Check, commit, open a PR.**
   - Run `python3 -I scripts/build.py --check`, `claude plugin validate --strict .`, `claude plugin validate --strict plugins/my-skills` and `python3 -m pytest -q`.
   - Commit, then push with `git push -u origin <branch>`, over HTTPS in Jail.
   - Open a draft PR with `gh pr create --draft --assignee @me`, describing Before, After and How.
4. **Cross-review.** Follow the cross-review skill:
   - Follow the cross-review skill's reviewer selection and run `xreview pr <n> --author-family <family> --no-post` in the background. Report a stall after 5 minutes, a failure, or completion.
   - Apply the findings you agree with, commit, and push.
   - Run the one follow-up review if the work changed after Pass 1. If the work is unchanged, settle any disputed findings as the cross-review skill says.
   - List the disagreements you settled under **Decided for you**. If a decision meets the shared Handoff decisions rule's conditions, ask during the turn using that rule.
5. **Hand it over.** Follow the shared cross-review and PR handoff rules for draft status, CI on the current head, readiness, and the merge request. Apply the shared Handoff decisions rule to any open decision.

## After the user merges

- **Claude:** the plugin updates on the account within a few minutes, and new sessions pick it up. A session that's already running may need `/reload-plugins`.
- **Codex and Grok Build:** the session-start refresh hook pulls the install clone and relinks `~/.agents/skills/` (which also updates `~/.gemini/config/plugins/claude-skills` on machines with Antigravity).
- **Antigravity- or OpenCode-only sessions:** run `~/.claude-skills/bin/refresh` once if no Claude Code, Codex or Grok Build session has started since the merge.

Clean up the worktree with `git worktree remove <tmp dir>`, then delete the branch.
