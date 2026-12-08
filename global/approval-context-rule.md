## Command approvals (claude-skills)

Before running any shell command or tool call that may trigger a user permission or sandbox-bypass prompt:
- Tell the user in chat first (using a mid-turn user-message tool when available, or visible chat text right before the tool call) the exact command or target path and one short sentence explaining why approval is needed.
- Keep credential references unexpanded (such as `$TOKEN` or file placeholders) and redact any literal secrets when showing a command in chat.
- Never trigger an unsandboxed command or outside-workspace write silently, because some harnesses display only a generic approval label such as "Ran command".
- When a sandboxed command fails and you retry it without the sandbox, post the exact command and reason before making the retry call.
