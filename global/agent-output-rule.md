## User-facing output files (claude-skills)

Save files you create for the user under `.agent-output/` at the project root. Keep requested source changes and explicitly authorized publications at their intended paths. Before writing an output, run `~/.claude-skills/bin/agent-output prepare <project-directory> <relative-file>` and use the absolute path it prints. In Git, the helper checks the correct worktree, rejects tracked or staged outputs, and verifies that Git ignores the directory and the file. If it fails, explain the blocker and leave the file unwritten. For projects outside Git, use the same folder at the project root. Link the output in chat with its absolute path.

Never force-add `.agent-output/` files. Run `~/.claude-skills/bin/agent-output check-staged <project-directory>` after staging and before committing. Stop if it fails. Git ignore rules can be overridden. These checks verify the ignore rules and index when they run.
