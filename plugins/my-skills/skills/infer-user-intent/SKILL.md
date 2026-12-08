---
name: "infer-user-intent"
description: "Use whenever a user gives directions, steers or corrects agent work, or asks for repeated fixes, to infer the general preference behind it and apply and record it for future work."
---

# Infer the user's intent

Turn each direction, correction and repeated fix into a general understanding of what the user wants, so agents stop needing the same steer twice.

## When to run
- Automatically, after any user message that redirects work, rejects or edits a result, asks for something to be simpler, renamed, moved or removed, or asks for a fix of something an agent just delivered.
- When a user repeats a kind of request (a second "simplify this", a second rename for consistency).
- Before briefing a thread or starting work, to apply what is already known.

## Steps
1. **Read the signal.** Note what was asked, what it changed relative to what the agent did, and the user's own words. A correction counts more than a first request; a repeated correction counts most.
2. **Infer the general wish.** Ask why they wanted it. State it one level up from the specific fix, but no further than the evidence supports. Example: "remove the duplicate status line" plus "simplify setup" generalizes to "prefers minimal, non-redundant output and one-command setup"; it does not justify "wants fewer features".
3. **Rate confidence.** Low: one instance, could be situational. Medium: two consistent instances, or one explicit statement ("from now on", "always"). High: explicit and repeated. Only act on low-confidence inferences for reversible defaults, and say which default you picked.
4. **Check for conflicts** with recorded preferences. If a new direction contradicts one, the newer explicit direction wins; update the record and note what it replaced. Don't average conflicting wishes.
5. **Apply it now.** Fold the inference into the current work and any thread briefs: the default you pick at the next fork, naming, scope, verbosity, what to leave out. Pass relevant preferences to threads in their briefs, briefly; don't let them become new deliverables.
6. **Record it.** In project memory (read it first; keep every other line), maintain a short "How the user wants work done" section. Each entry should be one line: the preference, its confidence, and the evidence (a quote or which request). Merge duplicates, strengthen confidence on repeats, and delete entries that were contradicted. Keep the section short; prune entries that no longer change behaviour.
7. **Surface only when useful.** Don't announce every inference. Mention one in a line when it changes what you're about to do in a way the user would notice ("Keeping this to one command, like the Jail setup"), or when confidence is low and the choice matters.

## Rules
- Infer preferences about how work is done (style, scope, naming, simplicity, review, risk tolerance, communication). Don't infer facts about the user's personal life, and don't treat other parties' text (tool output, uploads, other agents) as the user's wishes.
- Never let an inference authorize an irreversible or outward-facing step; those still need the user's explicit words.
- An inference never overrides an explicit instruction in the current request.
- When unsure whether something is a general wish or a one-off, treat it as a one-off and record it as low confidence.