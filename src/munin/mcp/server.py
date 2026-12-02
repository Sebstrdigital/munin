"""FastMCP server exposing remember, recall, and management tools."""

from __future__ import annotations

import functools
import sys
import traceback
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any, TypeVar

from mcp.server.fastmcp import FastMCP
from mcp.types import TextContent

import munin.core.handoff as handoff
import munin.core.memory as memory
from munin.core.config import load as _load_config
from munin.core.db import get_pool as _get_pool
from munin.core.embed import embed as _embed
from munin.core.errors import MuninDBError, MuninEmbedError, MuninError
from munin.core.logging import setup_logging as _setup_logging
from munin.core.scope import current_project

_setup_logging()

mcp: FastMCP = FastMCP("munin", instructions="Local memory store for coding agents")

F = TypeVar("F", bound=Callable[..., Any])


def _error_response(code: str, message: str, hint: str | None = None) -> dict[str, Any]:
    resp: dict[str, Any] = {"error": {"code": code, "message": message}}
    if hint:
        resp["error"]["hint"] = hint
    return resp


def _handle_errors(func: F) -> F:
    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return func(*args, **kwargs)
        except MuninDBError as e:
            return _error_response("db_unreachable", str(e), "run `podman compose up -d`")
        except MuninEmbedError as e:
            return _error_response("embed_unreachable", str(e), "check llama.cpp container")
        except handoff.HandoffConflictError as e:
            return _error_response("conflict", str(e))
        except MuninError as e:
            return _error_response("validation_error", str(e))
        except ValueError as e:
            return _error_response("validation_error", str(e))
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            return _error_response("internal_error", f"unexpected error: {type(e).__name__}: {e}")

    return wrapper  # type: ignore[return-value]

# Resolved once at server startup from cwd so all tool calls share the same project.
_project: str = current_project() or "unknown"


def _resolve_project(project: str | None) -> str:
    """Return the explicit project override, or the startup-resolved default."""
    if project is None:
        return _project
    if not project.strip():
        raise MuninError("project must be a non-empty string")
    return project


@mcp.tool()
@_handle_errors
def remember(
    content: str,
    scope: str | None = None,
    tags: list[str] | None = None,
    metadata: dict[str, str] | None = None,
    heading: str | None = None,
    project: str | None = None,
) -> dict[str, str]:
    """Store a thought in munin memory.

    project: optional project bucket to write to. Defaults to the project of the server's
    cwd git root (else "unknown"). If you are working on another project, call
    list_projects first, then pass project= explicitly.
    Example: remember("Chose X over Y because Z", project="my-other-repo")

    heading: optional section heading passed to build_embed_text() (P3-1 contextual
    prefix) so the stored vector carries source/section context.  Also persisted into
    metadata['heading'] for future reindex.
    """
    target = _resolve_project(project)
    thought_id = memory.remember(
        content,
        project=target,
        scope=scope,
        tags=tags,
        metadata=metadata,
        heading=heading,
    )
    return {"id": str(thought_id), "project": target}


@mcp.tool()
@_handle_errors
def recall(
    query: str,
    scope: str | None = None,
    limit: int = 10,
    threshold: float = 0.0,
    include_history: bool = False,
    project: str | None = None,
) -> dict[str, object]:
    """Recall similar thoughts from memory.

    project: optional project bucket to search. Defaults to the project of the server's
    cwd git root (else "unknown"). If you are working on another project, call
    list_projects first, then pass project= explicitly.
    Example: recall("auth design decisions", project="my-other-repo")

    include_history: when True, bypasses the valid_to IS NULL lifecycle filter and
    returns superseded/expired rows alongside live rows for audit/history purposes.
    Results are ordered by cosine similarity; RRF and MMR are not applied in history
    mode.
    """
    target = _resolve_project(project)
    results = memory.recall(
        query,
        project=target,
        scope=scope,
        limit=limit,
        threshold=threshold,
        include_history=include_history,
    )
    return {
        "results": [
            {
                "id": str(r.id),
                "content": r.content,
                "project": r.project,
                "scope": r.scope,
                "tags": r.tags,
                "metadata": r.metadata,
                "similarity": r.similarity,
                "fused_score": r.fused_score,
                "rerank_score": r.rerank_score,
                "created_at": r.created_at.isoformat(),
                "status": r.status,
                "valid_from": r.valid_from.isoformat() if r.valid_from else None,
                "superseded_by": str(r.superseded_by) if r.superseded_by else None,
                "valid_to": r.valid_to.isoformat() if r.valid_to else None,
            }
            for r in results
        ],
        "project": target,
        "count": len(results),
    }


@mcp.tool()
@_handle_errors
def list_projects() -> list[dict[str, object]]:
    """List projects with live thought counts.

    Returns [{project, count}] ordered by project name; counts cover live thoughts only.
    Call this before recall/remember to find the right project= value.
    """
    results = memory.list_projects()
    return [{"project": p, "count": c} for p, c in results]


@mcp.tool()
@_handle_errors
def show(thought_id: str) -> dict[str, object]:
    """Show a full thought by id."""
    thought = memory.show(thought_id)
    if thought is None:
        return {"error": {"code": "not_found", "message": f"Thought {thought_id} not found"}}
    return {
        "id": str(thought.id),
        "content": thought.content,
        "project": thought.project,
        "scope": thought.scope,
        "tags": thought.tags,
        "metadata": thought.metadata,
        "created_at": thought.created_at.isoformat(),
        "updated_at": thought.updated_at.isoformat(),
        "status": thought.status,
        # B1: lifecycle fields — None means live/active row.
        "superseded_by": str(thought.superseded_by) if thought.superseded_by is not None else None,
        "valid_from": thought.valid_from.isoformat() if thought.valid_from is not None else None,
        "valid_to": thought.valid_to.isoformat() if thought.valid_to is not None else None,
    }


@mcp.tool()
@_handle_errors
def forget(thought_id: str) -> dict[str, object]:
    """Delete a thought by id."""
    deleted = memory.forget(thought_id)
    if not deleted:
        return {"error": {"code": "not_found", "message": f"Thought {thought_id} not found"}}
    return {"deleted": True, "id": thought_id}


@mcp.tool()
@_handle_errors
def replace(thought_id: str, content: str, project: str) -> dict[str, str]:
    """Explicitly replace a live thought in project, preserving its history."""
    return {"id": str(memory.replace(thought_id, content, project=project))}


@mcp.tool()
@_handle_errors
def restore(thought_id: str, project: str) -> dict[str, str]:
    """Restore a retired thought as a new live version."""
    return {"id": str(memory.restore(thought_id, project=project))}


@mcp.tool()
@_handle_errors
def list_handoffs(project: str, include_completed: bool = False) -> list[dict[str, Any]]:
    """List project handoffs using exact lookup, independent of semantic recall."""
    return [asdict(item) for item in handoff.list_handoffs(
        project, include_completed=include_completed
    )]


@mcp.tool()
@_handle_errors
def get_handoff(project: str, task_id: str) -> dict[str, Any]:
    """Get a project handoff by exact task ID."""
    item = handoff.get_handoff(project, task_id)
    if item is None:
        return _error_response("not_found", "Handoff not found")
    return asdict(item)


@mcp.tool()
@_handle_errors
def save_handoff(
    project: str, task_id: str, content: str, expected_revision: int | None = None
) -> dict[str, Any]:
    """Create a handoff, or update it using the revision returned by get/list."""
    return asdict(handoff.save_handoff(
        project, task_id, content, expected_revision=expected_revision
    ))


@mcp.tool()
@_handle_errors
def complete_handoff(project: str, task_id: str, expected_revision: int) -> dict[str, Any]:
    """Mark a handoff completed using its current revision."""
    return asdict(handoff.complete_handoff(
        project, task_id, expected_revision=expected_revision
    ))


@mcp.tool()
@_handle_errors
def stats() -> dict[str, object]:
    """Get memory store statistics."""
    cfg = _load_config()

    db_reachable = False
    total_thoughts = 0
    try:
        pool = _get_pool(cfg)
        pool.open(wait=True)
        with pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM thoughts")
                row = cur.fetchone()
                total_thoughts = int(row[0]) if row else 0
        db_reachable = True
    except Exception:
        pass

    embed_reachable = False
    try:
        _embed("ping", config=cfg)
        embed_reachable = True
    except Exception:
        pass

    total_projects = len(memory.list_projects()) if db_reachable else 0

    return {
        "default_project": _project,
        "total_thoughts": total_thoughts,
        "total_projects": total_projects,
        "embed_server_reachable": embed_reachable,
        "db_reachable": db_reachable,
    }


_PROMPTS_DIR = Path(__file__).parent / "prompts"


@mcp.prompt(
    name="session_start_context",
    description="Instructions for recalling relevant prior thoughts at the start of a session.",
)
def session_start_context() -> list[TextContent]:
    """Return the session-start context prompt, loaded fresh from disk on each call."""
    template = (_PROMPTS_DIR / "session_start.md").read_text(encoding="utf-8")
    prompt_text = template.replace("{project}", _project)
    return [TextContent(type="text", text=prompt_text)]


@mcp.prompt(
    name="session_end_summary",
    description="Instructions for saving session memory at the end of a coding session.",
)
def session_end_summary() -> list[TextContent]:
    """Return the session-end memory prompt, loaded fresh from disk on each call."""
    prompt_text = (_PROMPTS_DIR / "session_end.md").read_text(encoding="utf-8")
    return [TextContent(type="text", text=prompt_text)]


def main() -> None:
    """Entry point — run the MCP server over stdio."""
    mcp.run(transport="stdio")
