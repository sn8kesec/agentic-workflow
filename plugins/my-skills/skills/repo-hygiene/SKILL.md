---
name: repo-hygiene
description: Check the user's GitHub repos and local clones for stale PRs, merged or orphaned branches, leftover worktrees and stashes, legacy instruction files (CLAUDE.md, GEMINI.md, GROK.md), conflicts and failing CI, then report what needs doing and a ready cleanup. Use on the scheduled hygiene run, after a merge pass, or when the user asks to tidy, clean up or audit repos/branches/PRs.
---

# Repo hygiene

Find what's stale or broken across the user's repos and tell them, in one short report, what to do. The inventory step is read-only. Deleting or closing anything happens only after the user approves this run's list.

## Repos
Inspect the repositories the user names or the clones they authorize. Use HTTPS when SSH is unavailable.

**Where you are decides the scope:**
- **Clones present**: check GitHub and local clones you can identify. In Jail, check `/workspace/<repo>` and any other GitHub clone directly under `/workspace`. On the Mac, also look under `~/Projects`.
- **No clones**: check GitHub only.
- **No `gh` or no network** (claude.ai chat or mobile): say the check can't run here, and stop.

## 1. Inventory
Before running the inventory, verify each clone's `origin` points to the GitHub repository it is paired with. Fetch the verified clone over HTTPS with `git -C <clone> fetch -q --prune https://github.com/<slug>.git '+refs/heads/*:refs/remotes/origin/*'`. Run the inventory after fetching so its upstream and merge checks use the updated refs. If origin verification or fetch fails, report the clone as unchecked and leave it out of cleanup.

This skill's `scripts/inventory.py` sits next to this file. Find its path from wherever this SKILL.md was loaded; for an account-synced copy that's under `~/.claude/skills/synced/`. Pass `owner/repo=<clone path>` for each repo that has a clone, and plain `owner/repo` when it doesn't:
```bash
python3 -I <this skill's folder>/scripts/inventory.py \
  example/account-tools=/workspace/account-tools example/service=/workspace/service
```
If memory is available, read it for parked PRs, owners and in-flight work. Without memory, treat every open PR and every `codex/*` branch as owned, and leave them alone.

## 2. Classify
**Safe to delete:** a remote branch whose PR is MERGED, with no commits after the merge. Squash merges leave `ahead > 0`, so compare the branch tip with the PR's `headRefOid`: same commit → safe. If the branch has later commits, check whether their content reached the default branch some other way (`git log --grep`, `git diff tip origin/<default> -- <files>`). Only then is it safe.
**Ask the user:** a branch whose PR was CLOSED without merging, or a branch with no PR, when it holds commits found nowhere else. Say what it contains in one line.
**Stale PR:** open and either (a) CONFLICTING, (b) checks FAILURE, or (c) idle more than 7 days (drafts: 14). Name the owner. Recommend fix, ping the owner, or close.
**Local:** report branches merged into origin's default branch or whose upstream is gone. Local branch deletion is report-only during hygiene runs. Clones checked out on a merged branch with a clean tree. The default branch behind origin. Stashes. Worktrees that are `prunable`.
**Instruction files:** any `CLAUDE.md`, `.claude/CLAUDE.md`, `CLAUDE.local.md`, `GEMINI.md` or `GROK.md` in `instruction_files.legacy`, `local.legacy_instruction_files` or `local.untracked_local_instruction_files`, or any `AGENTS.md` over 24,000 bytes (`instruction_files.agents_md_bytes > 24000` or `local.oversized_agents_md`). Report these under **ask-first items** (never delete them in `repo-cleanup.sh`), recommending a reviewed PR to consolidate unique rules into `AGENTS.md`.

**Never touch, only report:**
- PRs and branches memory marks as parked, or as owned by an active session or Codex. Codex owns branches named `codex/*` that are still open.
- The branch of any open PR.
- A worktree under another session's scratchpad (`/tmp/claude-*/…/scratchpad/…`).
- A worktree path on the user's Mac (`/Users/…`). It exists on the host even though git here calls it prunable.
- A checkout whose tree is dirty or whose current branch is unmerged.

## 3. Report
Keep it short. Lead with **what needs the user** (PRs to review or merge, decisions), then **cleanup ready** (counts per repo plus the exact list), then **ask-first items**. When nothing is actionable, the whole report is one line: "Repos clean as of <date>".

**Never classify from an incomplete inventory.** If a repo has an `error`, or its `local.errors` isn't empty, or any field you need is `null`, list that repo as "couldn't check" and leave it out of the cleanup.

Run `~/.claude-skills/bin/agent-output prepare <project-directory> repo-cleanup.sh` before writing. Use the absolute path the helper returns under `.agent-output/`, replacing the previous script there. If preparation fails, report the error and leave the script unwritten.

Treat inventory values as shell data. Single-quote every branch, repository slug, and path in the generated script. Use Python's `shlex.quote` to escape shell arguments, including any embedded apostrophes. Quote the full argument when a value is part of an API path, URL, refspec, or lease. The examples below show the quoting for simple values.

**The approval covers specific commits, not branch names.** The script records, for each item, the exact SHA the user approved (the branch `tip` from the inventory). It rechecks everything at the moment of deletion, and skips any item that has changed:
- **Remote branch:**
  1. Check that the PR is still MERGED: `gh api 'repos/<slug>/pulls/<n>' -q .merged`.
  2. Check that the branch has no open PR now: `gh pr list -R '<slug>' --head='<branch>' --state open --json number -q length` must be `0`.
  3. Check that it isn't parked, owned by an active session, or an open `codex/*` branch.
  4. Delete it with a push that GitHub refuses unless the branch is still exactly at the approved SHA. The check and the delete happen atomically, so a later push protects the branch:
     ```sh
     git push '--force-with-lease=refs/heads/<branch>:<approved sha>' -- 'https://github.com/<slug>.git' ':refs/heads/<branch>'
     ```
     A rejection means the branch moved. Print `skipped <branch>: changed since approval` and continue.
- **A changed item:** print `skipped <branch>: changed since approval`, then continue.

Keep local branch candidates out of the cleanup script. Local deletion needs a separate fix that checks the approved SHA at deletion time and preserves Git's merged-branch and worktree protections.

**Prerequisites:** fetching over HTTPS with `--prune` and fast-forwarding a clean default branch with `--ff-only` must both succeed. If either fails, the script stops before deleting anything (`set -eu` around that section).

Every command has a comment above it saying why it's safe, and the script can be rerun safely. Give the invocation `sh '<absolute path>'` in a standalone `sh` block with the absolute path properly quoted.

## 4. Act (only after the user's go for this run)
Run the cleanup yourself only when the user approves this run's list in words. Approval from an earlier run doesn't carry over. Afterwards, rerun step 1 and report any deletion that failed. Update the memory's workstreams section only when owners or PR states changed.

## Cadence
- Scheduled run: weekdays at 09:00 local. Report only.
- Event-driven run: at the end of any turn where a PR was merged or closed, check only that repo's merged PR branches, and add them to the next report instead of interrupting.
