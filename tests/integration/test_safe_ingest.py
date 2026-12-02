"""Database-level coverage for versioned ingestion and migration upgrades."""
from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

import pytest
from psycopg.errors import RaiseException

from munin.core.config import MuninConfig
from munin.core.db import get_pool
from munin.core.memory import remember, show

_PROJECT = "pytest_safe_ingest"
_VECTOR = "[" + ",".join(["1"] + ["0"] * 767) + "]"


def _store(
    cfg: MuninConfig, content: str, *, expected: UUID | None = None,
    path: str = "note.md", tags: list[str] | None = None,
) -> UUID:
    pool = get_pool(cfg)
    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT ingest_thought(%s, %s::vector, %s, %s, %s, %s::jsonb, %s)",
                (
                    content, _VECTOR, _PROJECT, "docs", tags or ["ingested"],
                    json.dumps({"source_path": path, "heading": "Section"}), expected,
                ),
            )
            return cur.fetchone()[0]


def test_changed_chunks_preserve_history_and_can_return_to_old_content(
    cfg: MuninConfig,
) -> None:
    old = _store(cfg, "Original chunk")
    original = show(old, config=cfg)
    new = _store(cfg, "Changed chunk", expected=old)
    retired = show(old, config=cfg)
    assert retired.content == original.content
    assert retired.metadata == original.metadata
    assert retired.created_at == original.created_at
    assert retired.superseded_by == new
    assert retired.valid_to is not None
    reverted = _store(cfg, "Original chunk", expected=new)
    assert reverted not in {old, new}
    assert show(new, config=cfg).superseded_by == reverted
    assert show(old, config=cfg) == retired
    assert show(reverted, config=cfg).status == "live"


def test_ingest_duplicate_does_not_overwrite_live_provenance(cfg: MuninConfig) -> None:
    other = remember(
        "Shared content", project=_PROJECT, scope="decision", tags=["original"],
        metadata={"source_path": "other.md", "heading": "Other"}, config=cfg,
    )
    before = show(other, config=cfg)
    old = _store(cfg, "Previous source content")
    assert _store(cfg, "Shared content", expected=old) == other
    assert show(other, config=cfg) == before
    assert show(old, config=cfg).superseded_by == other
    # Re-ingestion still converges without mutating the canonical row.
    assert _store(cfg, "Shared content") == other
    assert show(other, config=cfg) == before


def test_stale_ingest_batch_cannot_overwrite_newer_source_version(cfg: MuninConfig) -> None:
    old = _store(cfg, "First chunk")
    new = _store(cfg, "Current chunk", expected=old)
    before = show(new, config=cfg)
    with pytest.raises(RaiseException, match="source changed"):
        _store(cfg, "Delayed stale chunk", expected=old)
    with pytest.raises(RaiseException, match="source changed"):
        _store(cfg, "Delayed initial chunk")
    assert show(new, config=cfg) == before


def test_migration_repairs_legacy_null_fingerprints_without_deletion(cfg: MuninConfig) -> None:
    migration = Path(__file__).resolve().parents[2] / "sql" / "012_safe_lifecycle.sql"
    sql = migration.read_text()
    pool = get_pool(cfg)
    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DROP INDEX idx_thoughts_live_fingerprint")
            cur.execute(
                "INSERT INTO thoughts (content, embedding, project, metadata)"
                " VALUES ('Legacy duplicate', %s::vector, %s, '{\"writer\": 1}')"
                " RETURNING id", (_VECTOR, _PROJECT),
            )
            first = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO thoughts (content, embedding, project, metadata)"
                " VALUES ('Legacy duplicate', %s::vector, %s, '{\"writer\": 2}')"
                " RETURNING id", (_VECTOR, _PROJECT),
            )
            second = cur.fetchone()[0]
            cur.execute(sql)
            cur.execute(sql)
            cur.execute(
                "SELECT id, metadata, superseded_by, valid_to, content_fingerprint"
                " FROM thoughts WHERE project = %s ORDER BY id", (_PROJECT,),
            )
            rows = cur.fetchall()
    assert {row[0] for row in rows} == {first, second}
    assert {row[1]["writer"] for row in rows} == {1, 2}
    assert sum(row[2] is None and row[3] is None for row in rows) == 1
    assert all(row[4] is not None for row in rows)
