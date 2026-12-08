---
description: Run xreview diff on the current branch with opposing model families
---

Run a cross-model review on the committed branch changes using `xreview diff`.

1. Load the `cross-review` skill and follow it to choose the backend and the full invocation before running anything. The skill decides between native T3 reviewers and the CLI, and the command below is only the base form. Run the base form unchanged only when the skill says to.
2. Determine `--author-family` from the model the session is running, not from the provider that serves it: Claude -> `claude`, GPT -> `codex`, Gemini -> `gemini`, Grok -> `grok`. If the model belongs to none of these, ask before running.
3. Build a one-sentence `--brief` describing the branch goal, using `$ARGUMENTS` if provided or summarizing the commits against `origin/HEAD`.
4. Run `xreview diff --author-family <family> --brief "<goal>"`, plus the flags the skill selected, through the normal `shell` tool (never run shell expansion outside tool permissions).
5. If the command exits non-zero before a progress log appears, follow any `XREVIEW-NEXT` instruction. If there is none, report the error and stop. Otherwise monitor the progress log printed on stderr until `XREVIEW-END status=completed|failed`. Exit 2 is a failed review, never a clean result.
6. A review cycle has one Pass 1 and at most one follow-up (`--previous <Pass-1 receipt>`). `xreview` replaces a failed reviewer itself. Report each `XREVIEW-FAILED` line when it appears. During review execution, follow `XREVIEW-NEXT` in the same turn and wait for the user when it says `ask-user`. Never start a third pass or reset the cycle.
7. Report the review status, findings to fix, and any items under **Decided for you**. Ask for decisions during the turn and summarize open items under the shared Handoff decisions rule.
