---
name: "reconcile-threads"
description: "Use when a project has several active threads that may overlap or conflict, when asked to reconcile or sync threads, or before starting new work that touches a repo another thread already owns."
---

# Reconcile project threads

Get every thread in a project working on the same picture, with one owner per area of work and no conflicting changes, and tell the user exactly what they need to do next.

## Which tools to use
The steps below name the Claude Projects thread tools (`list_thread_sessions`, `fetch_thread`, `message_thread`, `read_memory`, `update_memory`, `list_project_prs`, `post_message`). Use whatever this surface has that does the same job:

| Job | Claude Projects | Claude Code in the desktop app | Anywhere else (plain CLI, Codex) |
|---|---|---|---|
| List threads | `list_thread_sessions` | `list_sessions` | Ask the user which sessions are active. |
| Read a thread | `fetch_thread` | the session's transcript or summary tools | Ask the user to paste its latest state. |
| Message a thread | `message_thread` | `SendMessage` to the session id | Give the user each brief to paste. |
| Memory | `read_memory` / `update_memory` | the memory files in the memory directory | `AGENTS.md`, or a notes file the user names |
| PR states | `list_project_prs` | `gh pr list` for each repo | `gh pr list` |

In T3 Code, use `t3_thread_list`, `t3_thread_read` and `t3_thread_send` for the first three jobs.

## The board
When `chief-board` is on PATH, the board is the shared record of work in progress. Start from it:
- Run `chief-board refresh`, then `chief-board list --json`. Use its rows for PR states and for each thread's last report. The board covers only its configured repositories and the PRs it already tracks, so for any other repository or PR a thread names, still look up the live state (`list_project_prs` or `gh pr list`). Still list the threads: a thread with no row is not on the board. A row does not say which files a thread is changing, so still read every thread that shares a repository with another active thread. A thread alone in its repository needs reading only when it has no row, when its row is more than a day old, or when its row disagrees with the PR state.
- The board reads PR states and activity itself. Never write, replace or clear another thread's report. When the board lacks a thread's open ask or pause, or shows one that has changed or ended, ask that thread to run `chief-board set` or `chief-board clear` itself. If the thread is finished or cannot be reached, list its title and the open ask or pause the board lacks, or its out-of-date row, in the step 7 report for the user.
- The board replaces the "Current workstreams" memory section in step 6. The report in step 7 lists only what the user must do, what changed and the unreachable threads' items above, and gives the board page's path instead of one bullet per thread.

Without `chief-board`, follow the steps as written.

If you can't list or read threads at all, say so in one line, run steps 2–4 and 7 from what the user tells you, and hand them the briefs to deliver. Don't pretend to have messaged a thread.

## Model
The user wants this skill run on a cheaper model. Do the gathering and analysis (steps 1–4) in a subagent on a cheaper model: Sonnet, or Haiku for a quick reconcile with few threads. In Codex, use a smaller model if one is available, and otherwise do it inline. Give the worker the thread list, memory, and the user's request. Have it return a structured result: ownership map, conflicts, decisions, per-thread brief text, a memory section, and the user checklist. The coordinator then sends the briefs, writes memory, and posts the report (steps 5–7) itself, since only it can message threads and post. Don't rerun the analysis on the main model.

## When to run
- Manually: the user asks to reconcile, sync, align, or "get everyone on the same page".
- Automatically: before starting a new thread whose work touches a repo, file, or directory another active thread is already changing; when a thread reports a conflict or a dependency on another thread; when the user puts a workstream on hold or changes priorities.

## Steps
1. **Inventory.** Call `list_thread_sessions` and `read_memory`. For each thread that isn't completed, `fetch_thread` (newest first) to get its goal, its current state, its open PRs and files, what it is waiting on, and any steps it has asked the user to take. Call `list_project_prs` for live PR states.
2. **Map ownership.** For each repo and path (and each shared file under /mnt/project-files), list which threads are changing it. Note dependencies between threads (A relies on B's interface) and any instruction from the user that changes scope (on hold, separate, priority).
3. **Find conflicts.** Look for: two threads editing the same files, a thread building on something another is changing, stale assumptions (a thread thinks a PR is open but it's merged), duplicate work, work the user put on hold that is still running, and files both PRs change (manifests, lockfiles, hashes) that need a merge order.
4. **Decide.** Give each area exactly one owning thread, split by files or directories. Put on-hold threads into a stopped state that can be resumed. Name the interfaces that must stay stable between owners. Prefer the thread already furthest along as the owner. Set a merge order when PRs touch shared files. Rename threads whose title no longer matches their scope.
5. **Brief each thread** with `message_thread`, attaching the user's message by id in `context_message_ids`. Say what it owns, what it must not touch, who owns the neighbouring areas, which interfaces to keep stable, and whether to proceed, pause, or hand off. Brief only the threads whose instructions change.
6. **Record it.** `read_memory`, then `update_memory` with a short "Current workstreams" section: each thread's scope, owner, state, key files, PRs and plans. Keep every other line.
7. **Report.** Post one `post_message` with two parts:
   - **Where things stand:** one bullet per thread, linked as [title](#cmsg_...), with its state and what it owns.
   - **What you need to do:** a numbered, ordered checklist of every action only the user can take, gathered from all threads. Include PRs to review or merge (linked, in the merge order you set), one-time setup (settings, secrets, app installs, tokens), commands to run on their machine (in a code block, copy-pasteable), things to test and report back, and decisions waiting on them. Mark which items block other work. If nothing is needed, say so in one line.
   End by saying that memory is updated.

## Rules
- Don't resolve a conflict by editing a thread's work yourself; route it through the owner.
- Never relay approval for a risky step in your own words; attach the user's message. A brief you send is a request: name yourself as the sender, and leave anything that needs the user's confirmation for the thread to ask the user.
- When the user's intent is ambiguous (which repo, which README), pick the most likely reading, say which, and offer the alternative in one line.
- Keep briefs short; don't add deliverables the user didn't ask for.
- In the user checklist, only list steps the threads actually asked for or that a PR's state requires; don't invent setup.