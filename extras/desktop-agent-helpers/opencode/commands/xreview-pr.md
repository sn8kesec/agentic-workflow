---
description: Run xreview pr on a pull request
---

Run a cross-model review on a pull request using `xreview pr`.

1. Extract the PR number from `$ARGUMENTS`, or use the current branch's PR if omitted.
2. Load the `cross-review` skill and follow it to choose the workflow, the backend and the full invocation before running anything, including before any checkout. The skill decides between native T3 reviewers, the CLI, and its network-restricted PR workflow, and the command below is only the base form. Run the base form unchanged only when the skill says to. When the skill's workflow uses `xreview pr`, check out the PR branch with `gh pr checkout <number>` first unless it is already checked out, because `xreview pr` reviews the checked-out PR.
3. Determine `--author-family` from the model the session is running, not from the provider that serves it: Claude -> `claude`, GPT -> `codex`, Gemini -> `gemini`, Grok -> `grok`. If the model belongs to none of these, ask before running.
4. Every workflow ends by publishing the review as a comment on the pull request: `xreview pr` posts it, and the network-restricted workflow posts it with the host's PR tool. Unless the user has already said to post it, ask before anything is published. For a local review, add `--no-post` to `xreview pr`, or stop before the posting step of the network-restricted workflow.
5. Run `xreview pr <number> --author-family <family>`, plus the flags the skill selected, through the normal `shell` tool (never run shell expansion outside tool permissions).
6. If the command exits non-zero before a progress log appears, follow any `XREVIEW-NEXT` instruction. If there is none, report the error and stop. Otherwise monitor the progress log printed on stderr until `XREVIEW-END status=completed|failed`. Exit 2 is a failed review, never a clean result. Exit 3 means the review completed but the PR comment could not be confirmed: check the PR for the comment before posting the saved text.
7. A review cycle has one Pass 1 and at most one follow-up (`--previous <Pass-1 receipt>`). `xreview` replaces a failed reviewer itself. Report each `XREVIEW-FAILED` line when it appears. During review execution, follow `XREVIEW-NEXT` in the same turn and wait for the user when it says `ask-user`. Never start a third pass or reset the cycle.
8. Keep the PR in draft while review, fixes, or verification are pending. Never merge it.
9. Report the clickable full PR URL, the review status, and any items under **Decided for you**. Ask for decisions during the turn and summarize open items under the shared Handoff decisions rule.
