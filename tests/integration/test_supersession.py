"""Integration tests for explicit, non-destructive thought lifecycle operations."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest

from munin.core.config import MuninConfig
from munin.core.db import get_pool
from munin.core.errors import MuninError
from munin.core.memory import recall, remember, replace, restore, show

_PROJECT = "pytest_lifecycle"


def test_similar_writes_never_retire_or_merge(cfg: MuninConfig) -> None:
    old_id = remember("We use PostgreSQL for storage", project=_PROJECT, config=cfg)
    new_id = remember("We use SQLite for storage", project=_PROJECT, config=cfg)
    assert old_id != new_id
    for thought_id in (old_id, new_id):
        thought = show(thought_id, config=cfg)
        assert thought is not None
        assert thought.status == "live"


def test_explicit_replacement_preserves_original_and_inherits_metadata(
    cfg: MuninConfig,
) -> None:
    old_id = remember(
        "Database is PostgreSQL", project=_PROJECT, scope="decision",
        tags=["db"], metadata={"source": "design"}, config=cfg,
    )
    before = show(old_id, config=cfg)
    new_id = replace(old_id, "Database is SQLite", project=_PROJECT, config=cfg)
    old = show(old_id, config=cfg)
    new = show(new_id, config=cfg)
    assert before is not None and old is not None and new is not None
    assert old.content == before.content
    assert old.metadata == before.metadata
    assert old.created_at == before.created_at
    assert old.valid_from == before.valid_from
    assert old.superseded_by == new_id
    assert old.valid_to is not None
    assert new.status == "live"
    assert new.scope == before.scope
    assert new.tags == before.tags
    assert new.metadata == before.metadata
    results = recall("Database", project=_PROJECT, threshold=-1, config=cfg)
    assert old_id not in {r.id for r in results}
    assert new_id in {r.id for r in results}


def test_exact_duplicate_leaves_all_existing_metadata_untouched(cfg: MuninConfig) -> None:
    thought_id = remember(
        "Identical bytes", project=_PROJECT, scope="decision",
        tags=["original"], metadata={"source": "original"}, config=cfg,
    )
    before = show(thought_id, config=cfg)
    duplicate = remember(
        "Identical bytes", project=_PROJECT, scope="different",
        tags=["different"], metadata={"source": "different"}, config=cfg,
    )
    assert duplicate == thought_id
    assert show(thought_id, config=cfg) == before
    other = remember("Identical bytes", project="pytest_other", config=cfg)
    assert other != thought_id


def test_retired_content_can_be_saved_as_new_version(cfg: MuninConfig) -> None:
    old_id = remember("Original content", project=_PROJECT, config=cfg)
    successor = replace(old_id, "Updated content", project=_PROJECT, config=cfg)
    before = show(old_id, config=cfg)
    saved = remember("Original content", project=_PROJECT, config=cfg)
    assert saved not in {old_id, successor}
    assert show(old_id, config=cfg) == before
    assert show(saved, config=cfg).status == "live"


def test_restore_copies_history_without_changing_successor(cfg: MuninConfig) -> None:
    old_id = remember(
        "Original restored content", project=_PROJECT,
        metadata={"source": "original"}, config=cfg,
    )
    successor = replace(old_id, "Successor stays live", project=_PROJECT, config=cfg)
    old_before = show(old_id, config=cfg)
    successor_before = show(successor, config=cfg)
    restored_id = restore(old_id, project=_PROJECT, config=cfg)
    restored = show(restored_id, config=cfg)
    assert restored is not None and restored.status == "live"
    assert restored_id not in {old_id, successor}
    assert restored.content == old_before.content
    assert restored.metadata == {"source": "original", "restored_from": str(old_id)}
    assert show(old_id, config=cfg) == old_before
    assert show(successor, config=cfg) == successor_before
    with pytest.raises(MuninError, match="conflicts"):
        restore(old_id, project=_PROJECT, config=cfg)
    assert show(old_id, config=cfg) == old_before


def test_invalid_lifecycle_targets_fail_without_changes(cfg: MuninConfig) -> None:
    old_id = remember("Live target", project=_PROJECT, config=cfg)
    with pytest.raises(MuninError, match="already live"):
        restore(old_id, project=_PROJECT, config=cfg)
    with pytest.raises(MuninError, match="not found in project"):
        replace(old_id, "Cross project", project="pytest_other", config=cfg)
    with pytest.raises(MuninError, match="not found in project"):
        restore(old_id, project="pytest_other", config=cfg)
    with pytest.raises(MuninError, match="not found in project"):
        restore(uuid4(), project=_PROJECT, config=cfg)
    successor = replace(old_id, "Updated target", project=_PROJECT, config=cfg)
    before = show(old_id, config=cfg)
    with pytest.raises(MuninError, match="retired"):
        replace(old_id, "Stale update", project=_PROJECT, config=cfg)
    assert show(old_id, config=cfg) == before
    assert show(successor, config=cfg).status == "live"


def test_replacement_conflict_rolls_back_and_same_content_is_noop(
    cfg: MuninConfig,
) -> None:
    old_id = remember("Source content", project=_PROJECT, config=cfg)
    conflict_id = remember("Conflicting live content", project=_PROJECT, config=cfg)
    before = show(old_id, config=cfg)
    conflict_before = show(conflict_id, config=cfg)
    with pytest.raises(MuninError, match="conflicts"):
        replace(old_id, "Conflicting live content", project=_PROJECT, config=cfg)
    assert replace(old_id, "Source content", project=_PROJECT, config=cfg) == old_id
    assert show(old_id, config=cfg) == before
    assert show(conflict_id, config=cfg) == conflict_before


def test_concurrent_duplicates_return_one_live_id(cfg: MuninConfig) -> None:
    def save(index: int):
        return remember(
            "Concurrent exact bytes", project=_PROJECT,
            metadata={"writer": index}, config=cfg,
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        ids = list(executor.map(save, range(4)))
    assert len(set(ids)) == 1
    assert show(ids[0], config=cfg).status == "live"


def test_concurrent_replacements_reject_losing_stale_writer(cfg: MuninConfig) -> None:
    old_id = remember("Concurrent source", project=_PROJECT, config=cfg)

    def update(content: str):
        try:
            return replace(old_id, content, project=_PROJECT, config=cfg)
        except MuninError:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(update, ["First new value", "Second new value"]))
    winners = [result for result in results if result is not None]
    assert len(winners) == 1
    assert show(old_id, config=cfg).superseded_by == winners[0]
    assert show(winners[0], config=cfg).status == "live"


def test_concurrent_restores_create_one_copy_without_touching_successor(
    cfg: MuninConfig,
) -> None:
    old_id = remember("Restore race source", project=_PROJECT, config=cfg)
    successor = replace(old_id, "Unchanged successor", project=_PROJECT, config=cfg)
    before = show(successor, config=cfg)

    def copy_retired(_: int):
        try:
            return restore(old_id, project=_PROJECT, config=cfg)
        except MuninError as exc:
            assert "conflicts" in str(exc)
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(copy_retired, range(2)))
    assert sum(result is not None for result in results) == 1
    assert show(successor, config=cfg) == before


def test_migration_rerun_preserves_history_and_metadata(cfg: MuninConfig) -> None:
    old_id = remember("Before rerun", project=_PROJECT, config=cfg)
    successor = replace(old_id, "After rerun", project=_PROJECT, config=cfg)
    old_before = show(old_id, config=cfg)
    new_before = show(successor, config=cfg)
    migration = Path(__file__).resolve().parents[2] / "sql" / "012_safe_lifecycle.sql"
    pool = get_pool(cfg)
    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(migration.read_text())
            cur.execute(migration.read_text())
    assert show(old_id, config=cfg) == old_before
    assert show(successor, config=cfg) == new_before
