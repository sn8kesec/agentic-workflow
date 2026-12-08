---
description: Run xreview plan on a plan markdown file
---

Run a cross-model review on a plan document using `xreview plan`. For a brief that another session or agent will carry out, use the `xreview-handoff` command instead.

1. Extract the target plan file path and optional goal from `$ARGUMENTS`. If no file path was provided, ask for it before running.
2. Load the `cross-review` skill and follow it to choose the backend and the full invocation before running anything. The skill decides between native T3 reviewers and the CLI, and the command below is only the base form. Run the base form unchanged only when the skill says to.
3. Determine `--author-family` from the model the session is running, not from the provider that serves it: Claude -> `claude`, GPT -> `codex`, Gemini -> `gemini`, Grok -> `grok`. If the model belongs to none of these, ask before running.
4. Run `xreview plan <file> --author-family <family> --brief "<goal>"`, plus the flags the skill selected, through the normal `shell` tool (never run shell expansion outside tool permissions). Omit `--brief` when no goal was provided.
5. If the command exits non-zero before a progress log appears, follow any `XREVIEW-NEXT` instruction. If there is none, report the error and stop. Otherwise monitor the progress log printed on stderr until `XREVIEW-END status=completed|failed`. Exit 2 is a failed review, never a clean result.
6. A review cycle has one Pass 1 and at most one follow-up (`--previous <Pass-1 receipt>`). `xreview` replaces a failed reviewer itself. Report each `XREVIEW-FAILED` line when it appears. During review execution, follow `XREVIEW-NEXT` in the same turn and wait for the user when it says `ask-user`. Never start a third pass or reset the cycle.
7. Report the receipt path, verified findings, and any items under **Decided for you**. Ask for decisions during the turn and summarize open items under the shared Handoff decisions rule.
