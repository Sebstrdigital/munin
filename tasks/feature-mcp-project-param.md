# Feature: MCP project parameter + project-aware guidance

## 1. Overview

munin MCP server resolves project ONCE at startup from cwd git root
(`server.py:_project = current_project() or "unknown"`). Tools `recall` and
`remember` have no `project` argument. Any agent whose cwd is not the target
repo (Hermes on VM 150, cwd `~/work/hermes` → project `hermes`) is locked into
one project and cannot read or write the others.

Core layer already supports it: `memory.recall(project=...)`,
`memory.remember(project=...)`, CLI has `--project/-p`. Gap is MCP layer only.

Side fix: `pyproject.toml` pins `mcp[cli]>=1.0`; mcp 2.x removed
`mcp.server.fastmcp.FastMCP` → fresh installs crash at import. Pin `<2`.

## 2. Goals

- `recall` and `remember` accept optional `project`; omitted → today's cwd
  behaviour, byte-for-byte.
- Agents can discover projects (`list_projects`) and are told, in tool
  descriptions and the session-start prompt, to pick one explicitly when cwd
  is not the target repo.
- Fresh `pip install .` works (mcp v1 pinned).
- Existing MCP consumers (Claude Code sessions in repos) see no behaviour
  change.

## 3. User Stories

### US-001: Target a project explicitly from recall and remember
**Description:** As an agent running outside the target repo (Hermes), I want
to pass `project` to `recall` and `remember` so that I read and write the
right memory bucket.

**Acceptance Criteria:**
- [ ] `recall(query, project="dua-factory")` returns only thoughts whose
      `project == "dua-factory"` and the response `project` field echoes
      `"dua-factory"`.
- [ ] `remember(content, project="homelab")` stores the thought under
      `homelab` and returns `{"id": ..., "project": "homelab"}`.
- [ ] Calling either tool without `project` behaves exactly as before: uses
      the startup-resolved cwd project (or `"unknown"`), response `project`
      field unchanged.
- [ ] `project=""` or whitespace-only is rejected with the standard
      `{"error": {"code": "validation_error", ...}}` shape (`_handle_errors`
      maps `MuninError` → `validation_error`), not a traceback.

### US-002: Agents are guided to choose a project
**Description:** As an agent, I want the tool descriptions and session-start
prompt to tell me how project scoping works so that I call `list_projects`
and pass `project` when my cwd is not the repo I'm working on.

**Acceptance Criteria:**
- [ ] `tools/list` shows `recall` and `remember` descriptions that name the
      default project rule (cwd git root, else `unknown`) and say to use
      `list_projects` + `project=` when working on another project.
- [ ] `list_projects` description states it returns `[{project, count}]`
      ordered by project name, live thoughts only (matches current
      implementation in `memory.list_projects`).
- [ ] `session_start_context` prompt mentions the startup project AND that
      other projects are reachable via `project=`; `{project}` placeholder
      still substituted.
- [ ] `stats` output includes `"default_project": "<startup project>"` so a
      caller can see what it is scoped to without guessing.

### US-003: Installable on a clean machine
**Description:** As an operator installing munin on a new host (e.g. the
Hermes VM), I want `pip install .` to yield a working `munin-mcp` so that I
don't hit the mcp 2.x FastMCP import crash.

**Acceptance Criteria:**
- [ ] `pyproject.toml` requires `mcp[cli]>=1.0,<2`.
- [ ] `python -c "from munin.mcp.server import mcp"` succeeds in a fresh venv
      built from the repo.
- [ ] `tests/mcp/test_mcp_smoke.py::_EXPECTED_TOOLS` and unit tests for
      `server.py` still pass; a new unit test covers the `project=` paths
      of US-001 with `memory.*` mocked (no DB).

## 4. Functional Requirements

- FR-1: `recall(query, scope=None, limit=10, threshold=0.0,
  include_history=False, project: str | None = None)`. Resolution:
  `project.strip() if project else _project`.
- FR-2: `remember(content, scope=None, tags=None, metadata=None,
  heading=None, project: str | None = None)`. Same resolution.
- FR-3: Empty/whitespace `project` → `invalid_argument` error via
  `_handle_errors` (raise `ValueError`, or whatever the decorator maps).
- FR-4: `_project` module global stays; default behaviour untouched.
- FR-5: `stats()` adds `default_project` key; existing keys unchanged.
- FR-6: Docstrings are the MCP descriptions (FastMCP reads `__doc__`) —
  write them for an LLM reader: short, rule first, example second.
- FR-7: `prompts/session_start.md` gains one line about `project=` scoping.
- FR-8: `pyproject.toml`: `"mcp[cli]>=1.0,<2"`.
- FR-9: New unit tests in `tests/unit/test_mcp_server.py` (or sibling file)
  using the existing mocking style there; assert forwarded kwargs to
  `memory.recall` / `memory.remember` and response `project` field.

## 5. Non-Goals

- Cross-project search (recall across all projects in one call) — needs
  core + SQL `match_thoughts` change; separate feature.
- `project` on `show`, `forget` (id-based) or `stats` (global).
- Any schema migration.
- Hermes-side work: skill text, VM venv redeploy, `~/.hermes/config.yaml` —
  manual post-merge step by Sebastian/Claude, not part of this run.
- Changing CLI behaviour.

## 6. Technical Considerations

- Repo: `~/work/git/munin`, branch off `main` (`86f8e58`), clean tree.
- Files: `src/munin/mcp/server.py`, `src/munin/mcp/prompts/session_start.md`,
  `pyproject.toml`, `tests/unit/test_mcp_server.py`,
  `tests/mcp/test_mcp_smoke.py` (only if tool set/shape assertions need it).
- `_handle_errors` decorator exists in `server.py`; reuse its error shape.
  Check what exception → `invalid_argument` mapping it has before adding.
- Validation available locally: `.venv/bin/python -m pytest tests/unit -q`
  (273 pass on main, ~1.5 s), `ruff check src tests`, `mypy src`.
  `tests/integration` and `tests/mcp` need Postgres at `localhost:5433`
  (`munin_test`) — NOT available on the Mac; do not block on them.
- Known debt: ~46 pre-existing ruff errors; net-new must be 0.

## 7. Success Metrics

- Hermes (after manual redeploy) can run `recall(query, project="unknown")`
  and get Sebastian's homelab notes; `remember(..., project="hermes")` still
  lands in `hermes`.
- Claude Code sessions in repos: zero observable change.

## 8. Open Questions

- None blocking. Whether `stats.default_project` should also appear in
  `recall`/`remember` responses — no, response `project` already echoes the
  resolved value.
