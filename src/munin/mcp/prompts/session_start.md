# Session Start Context — {project}

You are starting a new session in project **{project}**.

Before implementation, call `list_handoffs(project="{project}")` and read the
one matching the task, if any. Check its references against current project files.
Recall relevant prior context from munin memory.
Suggested queries (run one or more based on your current task):

- `recall("recent decisions {project}")` — architecture choices, known issues, gotchas
- `get_handoff(project="{project}", task_id="<task-id>")` — exact task state
- `recall("conventions {project}")` — coding style, tooling, workflow rules

Other projects are reachable too: call `list_projects` to see them, then pass `project=` to `recall` or `remember` (e.g. `recall("query", project="other-repo")`). Without `project=`, calls use **{project}**.

> Choose recall queries relevant to the task; memories and handoffs are leads, not
> authority over current project evidence.
