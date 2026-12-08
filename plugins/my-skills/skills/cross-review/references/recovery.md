# Review recovery

**Model note.** `xreview` reads `~/.local/share/chief/models.json` (or `$CHIEF_HOME/models.json`, the file `chief-models` manages) and skips reviewers recorded as out. A usage limit adds an entry with its reset time, or one hour when the time is unknown. A completed review clears that reviewer's entry.

- Start `xreview` in the background. Use a runner that survives turn interruptions when available. Record the full command, the snapshot, the exact progress log path from stderr, and any Pass-1 receipt.
- Keep `xreview watch <progress log>` running in the background, with `--spool <dir>` for native reviews. Without a background runner, check the log about every 2 minutes. Report a stall after 5 minutes without reviewer activity, a failure, or completion. The log shows each reviewer's current stage. Look for `XREVIEW-END status=completed|failed` to confirm the run ended, and check the process before starting another run. A pause in output can occur during normal reasoning.
- Reviewer execution defaults to 420 seconds (`--timeout`). A native request gets the `--timeout` limit to be claimed, again to launch, and again for the review once its task ID is recorded, always within the pass limit. The whole pass defaults to 1800 seconds (`--pass-timeout`), including GitHub calls and replacements. The timeout identifies the execution, auth, pass, or fallback reservation cap. The path printed as `attempt diagnostics` has private timing and event counts for each attempt, including a failed replacement.
- **Post every failure when it happens.** `xreview` prints `XREVIEW-FAILED` with the reviewer, the exact error, when it is back if known, and what replaced it. Copy those facts into your thread right away, and keep the pass running. When the line says the author's provider is also out, suggest reassigning the work. A stalled T3 task also needs `task_cancel` and a `failed` result.
- **Ask for help recovering the review only for `XREVIEW-NEXT ask-user`.** It means no reviewer could run. `XREVIEW-NEXT blocked` names a cause you fix or report, such as GitHub errors, and the command that continues. Report each reviewer's error and return time, and set the work to `needs-you` on `chief-board` when that command exists. For any other `XREVIEW-NEXT`, do the prerequisite it names, then run its command in a shell in the same turn. A native command creates its own spool and prints the path.
- The read-only sandbox reports its own refusals as `cancelled` or "User rejected the execution". Treat both as reviewer failures. Only a message from the user in this thread is a cancellation; never ask whether you may restart a reviewer.
- If `xreview` was stopped before it printed `XREVIEW-NEXT` (an app restart or a closed session), recover as soon as you run again. The cycle record's `last_report_path` under `<git-common-dir>/info/xreview-cycles/` and the receipt metadata identify the latest receipt for that pass and snapshot. Finished results are saved while the pass runs. For plans and handoffs, the final receipt is saved next to the file.
- On the same snapshot, continue from a failed receipt to preserve completed reviewers. Reviewers that failed are replaced; a reviewer that was interrupted runs again. Use the original mode, target, and options such as `--base` and `--brief`. Add `--retry-failed <failed receipt>` and remove `--reviewer`, `--model`, `--previous`, and `--followup-reviewer`. If the process stopped before writing a receipt, confirm any native tasks have settled before restarting the interrupted pass. A native retry uses a fresh spool. If the snapshot moved, review the current snapshot in the applicable pass. An unfinished Pass 1 starts fresh on the new snapshot. An unfinished follow-up uses the completed Pass-1 receipt with `--previous`.
- If the latest receipt for the pass and snapshot is complete, use that report. If the final PR snapshot check could not run, retry from the receipt to use the saved model results. If posting failed or timed out, check whether the comment exists before publishing the saved comment text. If a recovery attempt hits the same blocker, follow `XREVIEW-NEXT`. Honor a cancellation that the user states in this thread until they resume the task.

## Retry or reset commands

| What | Command |
|---|---|
| Retry failed leg | `xreview <mode> [target] --retry-failed <latest_failed_receipt>` resumes the review on the same snapshot and reuses finished results. |
| Change one failed reviewer's model | Add `--retry-model agy=gemini-4-neon-medium` to a failed Hydrogen retry. The receipt still pins the snapshot and any completed results. |
| Interactive reset | `xreview <mode> [target] --reset-cycle` resets the 2-pass lock when run interactively by the user in a TTY. It is a rare exception for stuck work. A refusal at the limit prints the exact command on an `XREVIEW-RESET-COMMAND:` line, or says why a reset cannot reach the record. Agents never reset, edit or delete cycle records. |

## If the follow-up is spent

See [reconciliation and handoff](../SKILL.md#reconcile-and-hand-off) for decisions and verification.

- After the follow-up, make only small fixes: a few lines that answer a finding, covered by a test or a check you ran, with no new logic and no change to security, permissions or data handling. Name each one in the handoff as unreviewed.

- If more changed, or a verified Important finding needs a larger fix, run no further pass on it and do not offer a reset. Take the first route that works:

  1. Split, when the PR can stand without the larger fix and is safe to merge with the finding open. Take the larger edit out, so the diff is the reviewed diff plus small fixes, and check that against the reviewed commit (compare three-dot diffs if the base moved). Fix the finding in a separate PR with its own two passes. A fix to code this PR adds waits until this PR merges. Apply the shared Handoff decisions criteria to the open finding before marking the PR ready. Name the finding and the fix PR (or the plan for it) in this PR and in the handoff.

  2. Accept or drop, when merging it would be unsafe (such as a security hole, data loss or a broken default branch) or it cannot stand without the fix. Keep the PR in draft and ask during the turn under the shared Handoff decisions rule.

  3. Reset, a rare exception for work that is stuck: neither route above works, because the fix cannot be separated and the user will neither accept nor drop the change. Say why it is stuck. Then rerun the completed follow-up's command (same mode, target and `--previous` receipt). `xreview` refuses it without a review and prints `XREVIEW-RESET-COMMAND:`, or says why a reset cannot reach the record. In that case, tell the user. Otherwise copy the command after `XREVIEW-RESET-COMMAND:` into a standalone `sh` block for the user. Never run it.

- A reset starts a new Pass 1. An accepted head gets a PR comment with the full SHA, the finding and the user's words, and the next push ends that waiver.

- A base merge that leaves the PR's diff alone needs no review. A base update that changes the diff of an unchanged head can use the follow-up, if it is still unused.

- A cycle that ran three or more passes under the earlier rule is at the limit, also when its last pass is unfinished.


## Review passes in Codex

In Codex, run review passes (`xreview plan|handoff|diff|pr`) with escalated permissions, outside the sandbox. Codex's sandbox (`CODEX_SANDBOX` set) blocks the reviewer CLIs. When a pass would start one at launch, `xreview` stops with exit code 2 before anything is recorded, and the pass is not used. Passes whose reviewers are all native T3 subagents can run inside the sandbox only while they stay native: a CLI fallback or replacement started later in the pass still fails there. Retries that only record finished results, and the read-only `xreview watch` helper can run inside the sandbox. If Codex cannot ask for escalation, give the user the command in an `sh` block to run in a terminal.

## PR readiness and handoff

Open the PR as a draft and keep it in draft while review, fixes, or verification are pending. Report the pending step. Before calling it ready, finish cross-review and any required follow-up, then verify final fixes. If CI is configured to run for the PR, confirm it passes on the current head. Verify the current head locally when the repository has no CI or its CI configuration skips this PR. While a decision under the Handoff decisions rule is pending, keep the PR in draft, give the user the link, and continue any work the decision leaves unblocked.

After marking the PR ready for review, recheck CI on the current head. When leaving draft starts additional checks, wait for them to run and pass. Name any pending step and who acts next. When the PR is ready for the user to merge, lead with a clickable Markdown link in chat, `[owner/repo#n](https://github.com/<owner>/<repo>/pull/<n>)`. Say the PR is ready to merge and ask the user to merge it. Include the review status and **Decided for you** items. Summarize open decisions under the shared Handoff decisions rule. Leave out a heading with nothing under it.

## Reviewer settings

Override models per vendor with `XREVIEW_MODEL_CLAUDE`, `XREVIEW_MODEL_CODEX`, or `XREVIEW_MODEL_AGY` (and `XREVIEW_EFFORT_<VENDOR>`). To review with Gemini Neon, set `XREVIEW_MODEL_AGY=gemini-4-neon-medium`. When neither native Antigravity nor the `agy` CLI is available, `xreview` runs a single reviewer for Claude and Codex authors. On Codex CLI older than `0.172.0`, the standalone Codex reviewer falls back to `gpt-6.1-sol`.
