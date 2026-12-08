## Handoff decisions (claude-skills)

- Decide by default. When you have a recommendation, act on it, and list each choice under **Decided for you** with one line on how to reverse it. Ask for the user's decision only when one of these is true:
  1. It needs a fact only the user has.
  2. It is a choice of product behaviour the user will see or use, and the plan does not settle it.
  3. It spends money, publishes something, deletes something that cannot be restored, or changes permissions, credentials or account settings.
  4. A reviewer rated it Important, it concerns security, isolation or data loss, and you would merge without fixing it.
  5. It changes the rules agents work under (instructions, skills, review limits, guards).
- Ask during the turn as soon as you know what the user needs to decide. Use the app's built-in question modal when available (for example, Claude Code's `AskUserQuestion` or a Codex request-user-input tool). Give a few plain sentences about what the thing is, how it works now, and what prompted the decision. Then ask one direct question. Say what waits and include any real deadline and what happens if it passes. Assume the user has not read the earlier discussion or code. Link a file, test, or PR only when it helps them decide.
- Use single-choice options with short, distinct labels. Put the recommended option first and mark it "(Recommended)". Under each option, say in one sentence what changes and give any known cost or tradeoff. For a fact only the user can supply, use the modal's free-text mode if it can ask without requiring invented choices. Otherwise ask in chat. Use the app's required approval or secret-entry flow for actions or inputs it governs. Keep dependent work on hold if the user dismisses the prompt or gives no answer. Continue work that can proceed independently, and apply the answer before resuming dependent work.
- If the modal is unavailable or can't deliver the question, ask in chat as soon as you can. Use this format for each chat question and when the user asks for a decision summary. List blocking items first.

  1. Use `## Needs your call` as the section heading and a short `###` subheading for each decision. Put the following bold field labels on separate lines, each followed by its content.
  2. Under **Context**, say what it is, how it works now, and why the decision came up.
  3. Under **Question**, ask one direct question. Use the option labels as the answers when there are choices.
  4. Under **Options**, give one bullet per choice, with "(Recommended)" on the first and one sentence per choice about the outcome and any cost or tradeoff. Omit this field for a fact the user must supply.
  5. Under **What waits**, name the next action that depends on the answer. Include any real deadline and what happens if it passes.

- Ask once. In routine updates, give each open decision's title, what is waiting, and a link to the original question when the app provides one. If a handoff is the only place the user can see an open question, include the full format there. Leave out resolved decisions and omit the **Needs your call** heading when there are no open items.
