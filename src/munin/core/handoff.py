"""Exact project/task handoffs with optimistic concurrency, independent of thoughts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from munin.core.config import MuninConfig
from munin.core.db import get_pool
from munin.core.errors import MuninError


@dataclass(frozen=True)
class Handoff:
    """The latest durable state of one task; completed tasks remain retrievable."""

    project: str
    task_id: str
    content: str
    status: Literal["active", "completed"]
    revision: int
    created_at: datetime
    updated_at: datetime


class HandoffConflictError(MuninError):
    """A create collided, or an update's expected revision no longer exists."""

    def __init__(self, project: str, task_id: str, expected_revision: int | None) -> None:
        self.project = project
        self.task_id = task_id
        self.expected_revision = expected_revision
        expectation = (
            "no existing handoff"
            if expected_revision is None
            else f"revision {expected_revision}"
        )
        super().__init__(
            f"Handoff conflict for {project!r}/{task_id!r}: expected {expectation}. "
            "Get the latest handoff before retrying."
        )


_COLUMNS = "project, task_id, content, status, revision, created_at, updated_at"


def _require_text(value: str, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")


def _require_revision(value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("expected_revision must be a positive integer")


def list_handoffs(
    project: str,
    *,
    include_completed: bool = False,
    config: MuninConfig | None = None,
) -> list[Handoff]:
    """List exact project matches in task-id order, active only by default."""
    _require_text(project, "project")
    pool = get_pool(config)
    pool.open(wait=True)
    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_COLUMNS} FROM handoffs "
                "WHERE project = %s AND (%s OR status = 'active') ORDER BY task_id",
                (project, include_completed),
            )
            return [Handoff(*row) for row in cur.fetchall()]


def get_handoff(
    project: str,
    task_id: str,
    *,
    config: MuninConfig | None = None,
) -> Handoff | None:
    """Retrieve one exact identity, including completed tasks, or return None."""
    _require_text(project, "project")
    _require_text(task_id, "task_id")
    pool = get_pool(config)
    pool.open(wait=True)
    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {_COLUMNS} FROM handoffs WHERE project = %s AND task_id = %s",
                (project, task_id),
            )
            row = cur.fetchone()
    return Handoff(*row) if row is not None else None


def save_handoff(
    project: str,
    task_id: str,
    content: str,
    *,
    expected_revision: int | None = None,
    config: MuninConfig | None = None,
) -> Handoff:
    """Create at revision 1, or replace/resume only the expected revision.

    None means create-only, never an unconditional overwrite. Every successful
    save sets status to active and advances an existing handoff's revision.
    Raises HandoffConflictError on an existing create or a missing/stale update.
    """
    _require_text(project, "project")
    _require_text(task_id, "task_id")
    _require_text(content, "content")
    if expected_revision is not None:
        _require_revision(expected_revision)
    pool = get_pool(config)
    pool.open(wait=True)
    with pool.connection() as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                if expected_revision is None:
                    cur.execute(
                        "INSERT INTO handoffs (project, task_id, content) VALUES (%s, %s, %s) "
                        "ON CONFLICT (project, task_id) DO NOTHING "
                        f"RETURNING {_COLUMNS}",
                        (project, task_id, content),
                    )
                else:
                    cur.execute(
                        "UPDATE handoffs SET content = %s, status = 'active', "
                        "revision = revision + 1, updated_at = clock_timestamp() "
                        "WHERE project = %s AND task_id = %s AND revision = %s "
                        f"RETURNING {_COLUMNS}",
                        (content, project, task_id, expected_revision),
                    )
                row = cur.fetchone()
                if row is None:
                    raise HandoffConflictError(project, task_id, expected_revision)
    return Handoff(*row)


def complete_handoff(
    project: str,
    task_id: str,
    *,
    expected_revision: int,
    config: MuninConfig | None = None,
) -> Handoff:
    """Mark the expected revision completed, retaining content and identity.

    Completion advances the revision, including an already-completed handoff.
    Raises HandoffConflictError if the handoff is missing or the revision is stale.
    """
    _require_text(project, "project")
    _require_text(task_id, "task_id")
    _require_revision(expected_revision)
    pool = get_pool(config)
    pool.open(wait=True)
    with pool.connection() as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE handoffs SET status = 'completed', revision = revision + 1, "
                    "updated_at = clock_timestamp() "
                    "WHERE project = %s AND task_id = %s AND revision = %s "
                    f"RETURNING {_COLUMNS}",
                    (project, task_id, expected_revision),
                )
                row = cur.fetchone()
                if row is None:
                    raise HandoffConflictError(project, task_id, expected_revision)
    return Handoff(*row)
