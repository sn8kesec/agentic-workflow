## Repository instructions (claude-skills)

Follow the project’s conventions for tracked agent instructions. Prefer a single `AGENTS.md` when establishing a shared convention with the project owner:
- Claude Code (`>= 2.1.277`, or `>= 2.1.281` on Bedrock, Vertex, Foundry or gateways) reads `AGENTS.md` in default project-instructions mode only when no `CLAUDE.md`, `.claude/CLAUDE.md` or `CLAUDE.local.md` exists in the repository or in a parent directory above the checkout (user-level `~/.claude/CLAUDE.md` does not suppress it). Grok Build loads both `AGENTS.md` and `CLAUDE.md` when both exist, spending context twice. Codex and Antigravity read `AGENTS.md` directly.
- Keep each `AGENTS.md` file under 24,000 bytes (Antigravity's per-file inline limit), and keep the combined instruction chain (`~/.codex/AGENTS.md` plus repository `AGENTS.md` files) within Codex's `project_doc_max_bytes` (`65536` on configured hosts; `32768` default).
- Never put credentials, tokens or machine-private notes in tracked instruction files.
- When you find a tracked `CLAUDE.md`, `.claude/CLAUDE.md`, `CLAUDE.local.md`, `GEMINI.md` or `GROK.md` in one of the user's repositories, follow the project’s instructions and get agreement before moving them.
