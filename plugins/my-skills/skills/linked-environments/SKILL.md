---
name: linked-environments
description: Use T3 Code linked environments when work belongs on another machine, such as a linked Mac, VM, or VPS. Discover the host, check its access, and route authorized commands, tests, builds, installs, or thread actions there before asking the user to run them or move the work.
---

# Work on a linked environment

1. Call `t3_environment_links` with no arguments. Find the reachable host and save its `environmentId`. If the label is ambiguous, confirm the intended host before dispatch. If the link is missing or expired, use `t3_environment_link` with the user's host description as the hint only if they asked to connect or work there. The user approves the link. Report unavailable tools or an unreachable host and its returned error.
2. For existing work, use `t3_thread_list` and `t3_thread_read` with the destination `environmentId`. Use `t3_thread_send` with that `environmentId`, the destination `threadId`, and `message` after reading the thread that already owns the task or checkout. Sending to a thread the link did not start requires `full-access` on the link. Name yourself as the sender and quote the user's words when forwarding their request.
3. For a new subtask, use `delegate_task` when delegation is allowed. Pass the destination under `target.environmentId`. Before selecting a provider or model there, check the destination's capabilities with `orchestrator_capabilities` and that `environmentId`, within the current tool's rules. Use the destination project this resolves to. If resolution is ambiguous, check `t3_project_list` on the destination and specify `target.projectId` when the tool supports it. A remote delegate uses the destination checkout and cannot request `isolation: "worktree"`. Use `t3_thread_launch` with the destination `environmentId` and project only when the user explicitly asks for a new top-level thread. Before requesting a worktree `workspaceStrategy`, verify the destination host, project, and intended base revision there. The launch can create the checkout before the new agent starts.

Put the destination checks first in the remote request. Ask the destination agent to verify its hostname, architecture, project path, and branch or revision before changing anything, and to stop if they differ from what you expect. Before editing files in a shared checkout, have it check for uncommitted changes and other work using the checkout. If isolation is needed, use an already suitable isolated checkout or report that the task needs an authorized worktree launch.

For a T3 tool action that accepts `environmentId`, pass the destination directly. Before a write, verify the `environmentId` and the project or thread ID it will affect. Follow the returned completion instructions. Report the destination thread link, what actually ran, and what verified the result.

## Access

| Link access | What it permits |
| --- | --- |
| `read-only` | Inspect information visible to the link. Starting execution or sending work requires the user to grant an execution-capable link. |
| `approval-required` | Route authorized work to a supervised session. Actions that require permission use that session's approval flow. |
| `auto-accept-edits` | Route work to a session that can accept edits automatically. Command approvals still follow the provider's policy. |
| `auto` | Route work to a session that can use its provider's automatic approval policy. The destination sandbox and provider restrictions still apply. |
| `full-access` | Allows messaging threads started outside this link when the caller and destination permit it. The link's access is a ceiling. The T3 access rule (`global/t3-access-rule.md`) sets thread `runtimeMode` to `auto` for all threads except Chief, including Chief's delegates. The user's authorization still governs the task. |

The caller's runtime and interaction mode, the link's access, and the destination's policy all apply. Below full access, the link can change only threads that same link started. It cannot change the destination's registered projects, settings, scheduled tasks, or links.

If dispatch is refused, identify the limit from the tool error. For a missing link grant or a thread owned by another link, the user can authorize a suitable link or act from the destination. For a caller-mode refusal, choose an allowed route or have the user act in a session with the required mode. A permission request after the destination starts is handled by that session's approval flow. Keep required secrets on the destination and never switch transports to evade a refusal.
