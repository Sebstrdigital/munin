# CLAUDE.md — munin

Guidance for Claude Code when working in this repo.

## Output Style

**Caveman mode default** — use `/caveman full` for all conversational replies and internal planning artifacts (epic, feature, sprint, debug, TODO). Drop articles, filler, pleasantries, hedging. Keep code, SQL, error messages, and file:line citations intact.

Full prose only for: code comments, commit messages, README, and anything explicitly meant for external readers.

## What munin Is

Local, language-agnostic memory store for coding agents (Claude Code, Cursor, Codex). Postgres + pgvector for storage, llama.cpp server for embeddings. Exposed via CLI (`munin`) and MCP server. Successor to OB1 prototype — same design, cleaner implementation.

## Stack

- **Storage:** postgres 16 + pgvector 0.8.2 (docker, port 5433)
- **Embeddings:** llama.cpp server running `nomic-embed-text-v1.5.Q4_K_M.gguf` (docker, port 8088, 768-dim, mean pooling)
- **Language:** Python 3.11+ (psycopg, typer, FastMCP)
- **Config:** `~/.config/munin/config.toml`
- **Logs:** `~/.local/state/munin/munin.log`

## Architecture

```
cli/ ─┐
      ├─> core/ ─> postgres (pgvector)
mcp/ ─┘          └> llama.cpp embed
```

- `core/` is the single source of truth. CLI and MCP are thin wrappers.
- DB stays dumb — embeddings computed client-side, passed as vectors.
- Single `thoughts` table with metadata filter (project, scope, tags).

## Key Docs

- `docs/decisions.md` — design decisions + rationale
- `docs/plan.md` — milestones M0–M5
- `docs/epic.md` — current epic (takt flow)
- `docs/features/` — feature specs
- `docs/sprints/` — sprint definitions

## Running the Stack

```bash
podman compose up -d
podman compose ps          # both healthy
podman compose logs -f llama-embed
```

## Conventions

- SQL migrations in `sql/NNN_name.sql`, applied in order.
- Python: ruff + mypy strict where practical.
- Tests: pytest, docker-compose.test.yml for integration.
- Commits: Conventional Commits, subject ≤50 chars.

## takt
final_gate: false
local_validation: false

## jCodeMunch
indexed_commit: 86f8e58b5e80e62643cb488330d70c7db4c44e6b
indexed_at: 2026-09-30T09:34:06Z

# context-mode — MANDATORY routing rules

You have context-mode MCP tools available. These rules are NOT optional — they protect your context window from flooding. A single unrouted command can dump 56 KB into context and waste the entire session.

## BLOCKED commands — do NOT attempt these

### curl / wget — BLOCKED
Any Bash command containing `curl` or `wget` is intercepted and replaced with an error message. Do NOT retry.
Instead use:
- `ctx_fetch_and_index(url, source)` to fetch and index web pages
- `ctx_execute(language: "javascript", code: "const r = await fetch(...)")` to run HTTP calls in sandbox

### Inline HTTP — BLOCKED
Any Bash command containing `fetch('http`, `requests.get(`, `requests.post(`, `http.get(`, or `http.request(` is intercepted and replaced with an error message. Do NOT retry with Bash.
Instead use:
- `ctx_execute(language, code)` to run HTTP calls in sandbox — only stdout enters context

### WebFetch — BLOCKED
WebFetch calls are denied entirely. The URL is extracted and you are told to use `ctx_fetch_and_index` instead.
Instead use:
- `ctx_fetch_and_index(url, source)` then `ctx_search(queries)` to query the indexed content

## REDIRECTED tools — use sandbox equivalents

### Bash (>20 lines output)
Bash is ONLY for: `git`, `mkdir`, `rm`, `mv`, `cd`, `ls`, `npm install`, `pip install`, and other short-output commands.
For everything else, use:
- `ctx_batch_execute(commands, queries)` — run multiple commands + search in ONE call
- `ctx_execute(language: "shell", code: "...")` — run in sandbox, only stdout enters context

### Read (for analysis)
If you are reading a file to **Edit** it → Read is correct (Edit needs content in context).
If you are reading to **analyze, explore, or summarize** → use `ctx_execute_file(path, language, code)` instead. Only your printed summary enters context. The raw file content stays in the sandbox.

### Grep (large results)
Grep results can flood context. Use `ctx_execute(language: "shell", code: "grep ...")` to run searches in sandbox. Only your printed summary enters context.

## Tool selection hierarchy

1. **GATHER**: `ctx_batch_execute(commands, queries)` — Primary tool. Runs all commands, auto-indexes output, returns search results. ONE call replaces 30+ individual calls.
2. **FOLLOW-UP**: `ctx_search(queries: ["q1", "q2", ...])` — Query indexed content. Pass ALL questions as array in ONE call.
3. **PROCESSING**: `ctx_execute(language, code)` | `ctx_execute_file(path, language, code)` — Sandbox execution. Only stdout enters context.
4. **WEB**: `ctx_fetch_and_index(url, source)` then `ctx_search(queries)` — Fetch, chunk, index, query. Raw HTML never enters context.
5. **INDEX**: `ctx_index(content, source)` — Store content in FTS5 knowledge base for later search.

## Subagent routing

When spawning subagents (Agent/Task tool), the routing block is automatically injected into their prompt. Bash-type subagents are upgraded to general-purpose so they have access to MCP tools. You do NOT need to manually instruct subagents about context-mode.

## Output constraints

- Keep responses under 500 words.
- Write artifacts (code, configs, PRDs) to FILES — never return them as inline text. Return only: file path + 1-line description.
- When indexing content, use descriptive source labels so others can `ctx_search(source: "label")` later.

## ctx commands

| Command | Action |
|---------|--------|
| `ctx stats` | Call the `ctx_stats` MCP tool and display the full output verbatim |
| `ctx doctor` | Call the `ctx_doctor` MCP tool, run the returned shell command, display as checklist |
| `ctx upgrade` | Call the `ctx_upgrade` MCP tool, run the returned shell command, display as checklist |
