# munin

Local memory store for coding agents.

## What it does

Munin is a local, language-agnostic memory system that lets you store and retrieve project context using semantic search. Named after Odin's raven of memory, it provides a Postgres + pgvector backend with an OpenAI-compatible embedding server, exposed via a CLI and MCP server. Automatically scope memories by Git project and recall context across projects when needed.

## Quickstart

### 1. Enter the project directory

```bash
cd munin
```

### 2. Download the models

munin embeds with EmbeddingGemma-300M and re-ranks recall with a bge-reranker-v2-m3
cross-encoder. Both are served locally by llama.cpp and must be present in `./models/`:

```bash
mkdir -p models
hf download ggml-org/embeddinggemma-300M-GGUF embeddinggemma-300M-Q8_0.gguf --local-dir ./models
hf download gpustack/bge-reranker-v2-m3-GGUF bge-reranker-v2-m3-Q8_0.gguf --local-dir ./models
```

### 3. Start the services

Using Podman (recommended, rootless):

```bash
podman compose up -d
```

Or Docker:

```bash
docker compose up -d
```

Wait for both services to report as healthy:

```bash
podman compose ps   # or: docker compose ps
```

### 4. Apply database migrations

Back up an existing database and stop all CLI, MCP, and ingest writers before
upgrading. Apply migrations on the database host with the tracked runner:

```bash
bash scripts/migrate.sh --dry-run
bash scripts/migrate.sh
```

Update every installed client and restart MCP servers before resuming writes;
older clients can still perform automatic semantic retirement.
Migration 012 keeps every row but retires duplicate live rows with identical
content and project, if such legacy duplicates exist. Review the backup before
changing historical retirements; the migration does not restore them.

### 5. Install the CLI

```bash
pipx install -e .
```

### 6. Verify the installation

```bash
munin doctor
```

### 7. Try the core commands

Store a memory:

```bash
munin remember "First thought from the quickstart"
```

Retrieve it:

```bash
munin recall "quickstart"
```

### 8. (Optional) Add to Claude Code

To use munin with Claude Code, add this to your `~/.claude/.mcp.json`:

```json
{
  "mcpServers": {
    "munin": {
      "command": "munin-mcp"
    }
  }
}
```

## Commands

| Command | Purpose |
|---------|---------|
| `munin remember <text>` | Store a memory with optional tags and scope |
| `munin recall <query>` | Semantic search over stored memories |
| `munin replace <id> <text> --project <project>` | Explicitly replace a live memory |
| `munin restore <id> --project <project>` | Restore a retired memory as a new live version |
| `munin handoff list|get|save|complete` | Manage task handoffs by project and task ID |
| `munin show [id]` | Display a specific memory or list all |
| `munin forget [id]` | Delete a memory |
| `munin projects` | List all projects in the memory store |
| `munin stats` | Show memory usage statistics |
| `munin import <file>` | Bulk import memories from JSONL |
| `munin doctor` | Self-diagnosis and health check |
| `munin completion` | Generate shell completions (bash, zsh, fish) |


### Memory and handoff workflow

Semantic similarity is used for recall, never to discard or retire a new memory.
Exact live duplicates are project-wide and leave existing metadata unchanged.
Use `munin recall <query> --project <project> --history --json` to search history
and `munin show <id> --json` to inspect lifecycle fields. History search is
similarity-ranked, not a complete timeline. `forget` permanently deletes a row
and can sever history links; use it only for intentional deletion.

When provenance matters, record a `kind` such as `decision`, `verified` or
`inference` and an evidence reference (file, commit, issue or document) in
metadata or the thought text. Metadata is caller-supplied, not independently
verified by Munin.

For active tasks, list `munin handoff list --project <project>`, then use
`munin handoff get <task-id> --project <project>` for exact lookup. Create with
`munin handoff save <task-id> <content> --project <project>`; updates require
`--revision <current-revision>`. Complete with `munin handoff complete <task-id>
--project <project> --revision <current-revision>`. A stale revision fails rather
than overwriting another agent's work. `list --all` includes completed tasks.
MCP exposes corresponding tools. Pass project explicitly, especially for
submodules or servers started outside the target repository.

Save selective state, next actions, blockers and references at milestones and task
switches. End hooks and prompts are reminders, not guaranteed capture. Check
retrieved memories against current project evidence.

## Architecture

```
cli/ ─┐
      ├─> core/ ─> postgres (pgvector)
mcp/ ─┘          └> llama.cpp embed
```

The `core/` module is the single source of truth. CLI and MCP share it; embeddings
are computed client-side. Memories live in `thoughts`; task handoffs use a
separate PostgreSQL table for exact task lookup and revision checks.

## Further reading

- [Remote client setup](docs/remote-client-setup.md) — connect Linux/Omarchy clients to an existing deployment
- [Design Decisions](docs/decisions.md) — rationale and architecture choices
- [Release Plan](docs/plan.md) — milestones M0–M5
- [Epic Documentation](tasks/epic-munin-v1.md) — user stories and acceptance criteria

## Status

Munin is in active development. See the [release plan](docs/plan.md) for upcoming features and milestones.
