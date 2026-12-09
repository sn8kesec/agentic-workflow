---
name: cross-review
description: Run loop-free parallel cross-model reviews (Claude Opus, Codex Sol, Antigravity Gemini Hydrogen, replacing any that cannot run) on a plan, handoff brief, branch diff or PR with xreview. Reconcile findings in at most 2 passes and list disagreements for the user. Use before presenting any plan for approval, before handing any brief to another session or agent, and before marking any PR ready, or when the user asks for a cross-review or second opinion.
---

# Cross-review

Follow the project’s review requirements and verify which material may be shared with each reviewer. Reports stay private unless the user approves posting them.

## Choose the execution backend first

If `XREVIEW_BACKEND=cli` is set, run the CLI command without a native spool. Otherwise, in T3 Code, check `orchestrator_capabilities` before starting `xreview`. Reuse the result under T3's capability-check rules. When `features.localSubscriptionReviews` is true, use [native T3 reviewers](references/t3-native.md) for each eligible primary or replacement reviewer. Read the [T3 backend rules](references/t3-native.md#backend-selection-in-t3) for CLI fallback, single-reviewer selection, follow-ups, and retries. Outside T3 Code, use the reviewer CLI. In Codex, read the [sandbox rules](references/recovery.md#review-passes-in-codex) before running a pass.

For a new PR cycle in a network-restricted T3 shell, read the [sandboxed PR workflow](references/t3-sandboxed-pr.md) before selecting the command. Keep any existing cycle on its original mode and receipt.

## Select reviewers and review target

`xreview` is installed to `~/.local/bin/xreview` by `claude-skills/bin/install --apply`. By default it resolves the authoring model family and runs both opposing primary model families in parallel inside a sanitized read-only snapshot (`handoff` mode runs only the first opposing primary reviewer that policy does not exclude).

| Authoring family (`--author-family`) | Default parallel reviewers | Replacements, in order |
|---|---|---|
| `claude` (`CLAUDECODE=1`, or Antigravity running Claude) | `codex` (`gpt-6.2-sol`, `medium`) + `agy` (`gemini-4-hydrogen-high`) | `claude` (same-family) |
| `codex` (Codex CLI / App) | `claude` (`claude-opus-5-5`, `medium`) + `agy` (`gemini-4-hydrogen-high`) | `codex` (same-family) |
| `gemini` (Antigravity running Gemini) | `claude` (`claude-opus-5-5`, `medium`) + `codex` (`gpt-6.2-sol`, `medium`) | `agy` (same-family) |
| `grok` (Grok Build) | `claude` (`claude-opus-5-5`, `medium`) + `codex` (`gpt-6.2-sol`, `medium`) | `agy` |

Always pass `--author-family claude|codex|gemini|grok` when the shell doesn't identify the authoring model, including in T3 Code and Antigravity. See [reviewer settings](references/recovery.md#reviewer-settings) for overrides and version-specific fallbacks.

**Replacements.** When a reviewer fails, hits a usage limit, is cancelled, or reaches its time limit, `xreview` starts the next reviewer in the same pass without retrying the first one. Other providers come first. A fresh session of the author's family runs only when no other provider can, and the receipt, report and heading label it same-family. If that session is also in use or fails, the pass completes with the reviews it has and says how many reviewers ran. On a follow-up, the replacement checks the Pass-1 findings of the reviewer it replaces. Grok is never a reviewer, and an older receipt that names Grok continues with a replacement. An explicit OpenCode Go review has no replacement.

These commands identify the review target. In T3, include the selected native flags or the checked CLI fallback on the initial pass, follow-up, and retry. Add `--native-spool` and `--native-reviewer` before running it when the pass includes native T3 reviewers.

| What | Command |
|---|---|
| Plan | `xreview plan <file> --author-family <family> --brief "<goal>"`. Saves `<stem>.review-N-<reviewers>.md` next to the plan. Review before showing a proposal or asking for approval or implementation, including after `/plan`. In Claude Code the `ExitPlanMode` hook runs Pass 1 and a follow-up if the text changes. Present only text covered by a completed review. If review is unavailable, report the blocker and hold the plan. |
| Handoff | `xreview handoff <file> --author-family <family> --brief "<goal>"`. Runs the first opposing primary reviewer that policy does not exclude (`codex` for Claude; `claude` for Codex, Gemini, and Grok). In T3, pass `--native-reviewer` for every eligible reviewer that could replace it too. Saves `<stem>.review-N-<model>.md` next to the file. |
| Branch | Commit first, then `xreview diff --author-family <family> --brief "<goal>"` (saves a local receipt in `.xreview-logs/`) |
| PR | `gh pr checkout <number>`, then `xreview pr <number> --author-family <family> --no-post` (saves a private receipt in `.xreview-logs/`) |
| Single follow-up | Run the same target with `--previous <Pass-1 receipt>` and omit `--reviewer`. Keep an explicit `--model` if the original sole reviewer completed Pass 1. Omit it if a substitute completed the review. Pass a native flag for every eligible reviewer, so a replacement can also run natively. Allowed once per cycle. Each reviewer checks its Pass-1 section and briefly scans the diff for regressions at `medium` effort. A rebase that only shifts hunk positions can use the follow-up. If the diff is unavailable, report the blocker and recover the original receipt or reviewed commits before retrying. `agy` keeps its Pass-1 model. |
| Post an authorized diff pass | `xreview post <receipt> <PR>` posts a completed diff-mode pass on its PR. When its diff equals the PR's diff, it counts as that PR's pass. Otherwise the comment says it does not cover the head. |

## Run and monitor the pass

Start the review in the background. Keep the full command, the snapshot, the progress log path, and the receipt. Run `xreview watch <progress log>` in the background with `--spool <dir>` for native reviews. Report failures as they happen, a stall after 5 minutes, and completion. Read [review recovery](references/recovery.md) for what to report, deadline rules, failed attempts, and interrupted runs.

Exit code `2` means the review **failed**: it was interrupted, the PR moved, or no reviewer could run. A pass that lost a reviewer but finished with a replacement, or with one reviewer, is complete and exits `0`. Say in the handoff which reviewers ran and which were same-family.

## Reconcile and hand off

The cycle lock (`flock`) allows at most two passes. Each cycle gets Pass 1, where two reviewers review the work in parallel, and then one follow-up, where each of those reviewers checks that its own findings were fixed.
1. Apply verified bug fixes and agreed suggestions in one pass. If the work changed, run the single `--previous` follow-up after committing code changes.
2. If the work is unchanged, stop after Pass 1 and settle any disagreements. For each reviewer conflict or finding you dispute, first check the shared Handoff decisions rule. If a criterion applies, ask during the turn using that rule. Otherwise, decide it and list it under **Decided for you** with one line per side, your choice, and how to reverse it. If you cannot choose, ask one more model a short tie-break question outside the review cycle. Follow a majority when there is one. If the extra opinion is unavailable or leaves the result tied or unclear, make the decision yourself. Before reporting your proposed decision, recheck criterion 4. If it applies, ask during the turn and keep the PR in draft.
3. Any third review attempt on the same cycle exits `1`, with or without new commits. The limit is kept per cycle. In diff mode a new merge base would start a new cycle, so after a base merge continue from the Pass-1 receipt with `--previous` instead of starting over; a finished cycle has no pass left. Never loop; settle remaining disagreements and reviewer-vs-reviewer conflicts as in step 2.
   - Before making changes after a follow-up, read the [rules for a spent follow-up](references/recovery.md#if-the-follow-up-is-spent).
4. Open PRs as drafts. Follow [PR readiness and handoff](references/recovery.md#pr-readiness-and-handoff) to finish review, verify the current head, mark it ready, and ask the user to merge.

If `xreview` isn't on PATH, tell the user to set up the install clone: `git clone https://github.com/sn8kesec/agentic-workflow.git` to `~/.claude-skills`, then run `~/.claude-skills/bin/install --apply`. Don't hand-roll a substitute.
