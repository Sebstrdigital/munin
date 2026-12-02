"""Unit tests for exact writes and explicit lifecycle operations."""

from __future__ import annotations

from unittest.mock import MagicMock
from uuid import UUID

import pytest

from munin.core.config import MuninConfig
from munin.core.errors import MuninError
from munin.core.memory import Thought, recall, remember, replace, restore

_FAKE_UUID = UUID("12345678-1234-5678-1234-567812345678")
_FAKE_VEC = [0.1] * 768

# Exact writes have no configurable semantic gates.
_CFG = MuninConfig(
    db_url="postgresql://x:x@localhost:5433/x",
    embed_url="http://localhost:8088",
    embed_dim=768,
    default_limit=10,
    embed_batch_size=32,
)



def _make_pool_mock(return_uuid: UUID = _FAKE_UUID) -> MagicMock:
    """Build a mock pool that returns return_uuid from fetchone."""
    cur = MagicMock()
    cur.__enter__ = lambda s: s
    cur.__exit__ = MagicMock(return_value=False)
    cur.fetchone.return_value = (return_uuid,)

    conn = MagicMock()
    conn.__enter__ = lambda s: s
    conn.__exit__ = MagicMock(return_value=False)
    conn.cursor.return_value = cur

    pool = MagicMock()
    pool.connection.return_value = conn
    return pool


class TestRemember:
    def test_auto_project_detection(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Auto-detected project from git root is used when project= omitted."""
        pool = _make_pool_mock()
        monkeypatch.setattr("munin.core.memory.embed", lambda *a, **kw: _FAKE_VEC)
        monkeypatch.setattr("munin.core.memory.get_pool", lambda *a, **kw: pool)
        monkeypatch.setattr(
            "munin.core.memory._scope.current_project", lambda: "munin"
        )

        result = remember("hello world", config=_CFG)

        assert result == _FAKE_UUID
        # Verify the SQL call used "munin" as project
        call_args = pool.connection().__enter__().cursor().__enter__().execute.call_args
        assert call_args[0][1][2] == "munin"

    def test_explicit_project_overrides(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Explicit project= takes precedence over auto-detection."""
        pool = _make_pool_mock()
        monkeypatch.setattr("munin.core.memory.embed", lambda *a, **kw: _FAKE_VEC)
        monkeypatch.setattr("munin.core.memory.get_pool", lambda *a, **kw: pool)
        monkeypatch.setattr(
            "munin.core.memory._scope.current_project", lambda: "munin"
        )

        result = remember("hello world", project="other", config=_CFG)

        assert result == _FAKE_UUID
        call_args = pool.connection().__enter__().cursor().__enter__().execute.call_args
        assert call_args[0][1][2] == "other"

    def test_no_git_root_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Raises MuninError when no git root found and no explicit project."""
        monkeypatch.setattr("munin.core.memory.embed", lambda *a, **kw: _FAKE_VEC)
        monkeypatch.setattr(
            "munin.core.memory._scope.current_project", lambda: None
        )

        with pytest.raises(MuninError, match="project could not be determined"):
            remember("hello world", config=_CFG)

    def test_returns_uuid_from_cursor(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Returns the UUID produced by the DB cursor's fetchone."""
        custom_uuid = UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        pool = _make_pool_mock(return_uuid=custom_uuid)
        monkeypatch.setattr("munin.core.memory.embed", lambda *a, **kw: _FAKE_VEC)
        monkeypatch.setattr("munin.core.memory.get_pool", lambda *a, **kw: pool)
        monkeypatch.setattr(
            "munin.core.memory._scope.current_project", lambda: "munin"
        )

        result = remember("something", project="proj", config=_CFG)

        assert result == custom_uuid

    def test_dedup_same_args_called_twice(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Exact dedup is enforced atomically by the SQL write function."""
        pool = _make_pool_mock()
        monkeypatch.setattr("munin.core.memory.embed", lambda *a, **kw: _FAKE_VEC)
        monkeypatch.setattr("munin.core.memory.get_pool", lambda *a, **kw: pool)
        monkeypatch.setattr(
            "munin.core.memory._scope.current_project", lambda: "munin"
        )

        r1 = remember("same content", project="proj", config=_CFG)
        r2 = remember("same content", project="proj", config=_CFG)

        assert r1 == _FAKE_UUID
        assert r2 == _FAKE_UUID

        cur = pool.connection().__enter__().cursor().__enter__()
        assert cur.execute.call_count == 2
        args1 = cur.execute.call_args_list[0][0][1]
        args2 = cur.execute.call_args_list[1][0][1]
        # content and project identical
        assert args1[0] == args2[0]  # content
        assert args1[2] == args2[2]  # project


@pytest.mark.parametrize(
    "legacy_settings",
    [
        {"remember_dedup_enabled": True, "remember_dedup_threshold": 0.0},
        {"remember_supersede_enabled": True, "remember_supersede_threshold": 0.0},
    ],
)
def test_old_settings_cannot_reenable_semantic_writes(
    monkeypatch: pytest.MonkeyPatch, legacy_settings: dict[str, object]
) -> None:
    """Even an old config object with enabled gates never triggers an ANN query."""
    from copy import copy

    cfg = copy(_CFG)
    for name, value in legacy_settings.items():
        setattr(cfg, name, value)
    pool = _make_pool_mock()
    monkeypatch.setattr("munin.core.memory.embed", lambda *a, **kw: _FAKE_VEC)
    monkeypatch.setattr("munin.core.memory.get_pool", lambda *a, **kw: pool)
    assert remember("distinct new content", project="proj", config=cfg) == _FAKE_UUID
    cur = pool.connection().__enter__().cursor().__enter__()
    assert cur.execute.call_count == 1
    assert "upsert_thought" in cur.execute.call_args.args[0]
    assert "<=>" not in cur.execute.call_args.args[0]


def _thought(*, project: str = "proj", retired: bool = False) -> Thought:
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    return Thought(
        id=_FAKE_UUID, content="old", project=project, scope="decision",
        tags=["storage"], metadata={"heading": "Architecture"}, created_at=now,
        updated_at=now, valid_from=now,
        valid_to=now if retired else None,
    )


def test_replace_builds_context_and_passes_exact_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import Mock

    pool = _make_pool_mock()
    original = _thought()
    embed_mock = Mock(return_value=_FAKE_VEC)
    monkeypatch.setattr("munin.core.memory.show", lambda *a, **kw: original)
    monkeypatch.setattr("munin.core.memory.embed", embed_mock)
    monkeypatch.setattr("munin.core.memory.get_pool", lambda *a, **kw: pool)
    assert replace(str(_FAKE_UUID), "new", project="proj", config=_CFG) == _FAKE_UUID
    cur = pool.connection().__enter__().cursor().__enter__()
    sql, params = cur.execute.call_args.args
    assert "replace_thought" in sql
    assert params[0] == _FAKE_UUID
    assert params[1] == "new"
    assert params[3] == "proj"
    assert "Architecture" in embed_mock.call_args.args[0]
    assert original.metadata == {"heading": "Architecture"}


@pytest.mark.parametrize("original", [None, _thought(project="other"), _thought(retired=True)])
def test_replace_rejects_invalid_target_before_embedding(
    monkeypatch: pytest.MonkeyPatch, original: Thought | None
) -> None:
    from unittest.mock import Mock

    embed_mock = Mock()
    monkeypatch.setattr("munin.core.memory.show", lambda *a, **kw: original)
    monkeypatch.setattr("munin.core.memory.embed", embed_mock)
    with pytest.raises(MuninError):
        replace(_FAKE_UUID, "new", project="proj", config=_CFG)
    embed_mock.assert_not_called()


def test_restore_uses_stored_embedding(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock

    pool = _make_pool_mock()
    embed_mock = Mock()
    monkeypatch.setattr("munin.core.memory.embed", embed_mock)
    monkeypatch.setattr("munin.core.memory.get_pool", lambda *a, **kw: pool)
    assert restore(str(_FAKE_UUID), project="proj", config=_CFG) == _FAKE_UUID
    cur = pool.connection().__enter__().cursor().__enter__()
    assert cur.execute.call_args.args == (
        "SELECT restore_thought(%s, %s)", (_FAKE_UUID, "proj")
    )
    embed_mock.assert_not_called()


@pytest.mark.parametrize("operation", ["replace", "restore"])
def test_lifecycle_resolves_project_and_rejects_missing_scope(
    monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    monkeypatch.setattr("munin.core.memory._scope.current_project", lambda: None)
    with pytest.raises(MuninError, match="project could not be determined"):
        if operation == "replace":
            replace(_FAKE_UUID, "new", config=_CFG)
        else:
            restore(_FAKE_UUID, config=_CFG)


@pytest.mark.parametrize("error_type", ["RaiseException", "UniqueViolation"])
def test_restore_surfaces_conflict_as_domain_error(
    monkeypatch: pytest.MonkeyPatch, error_type: str
) -> None:
    from psycopg import errors

    pool = _make_pool_mock()
    cur = pool.connection().__enter__().cursor().__enter__()
    cur.execute.side_effect = getattr(errors, error_type)("restore conflicts with live content")
    monkeypatch.setattr("munin.core.memory.get_pool", lambda *a, **kw: pool)
    with pytest.raises(MuninError, match="conflicts"):
        restore(_FAKE_UUID, project="proj", config=_CFG)


def test_history_recall_exposes_lifecycle_and_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = _thought(retired=True)
    pool = _make_pool_mock()
    cur = pool.connection().__enter__().cursor().__enter__()
    cur.fetchall.return_value = [
        (
            original.id, original.content, original.project, original.scope,
            original.tags, original.metadata, 0.9, original.created_at,
            original.updated_at, 0.9, _FAKE_UUID, original.valid_from, original.valid_to,
        )
    ]
    monkeypatch.setattr("munin.core.memory.embed", lambda *a, **kw: _FAKE_VEC)
    monkeypatch.setattr("munin.core.memory.get_pool", lambda *a, **kw: pool)
    results = recall("old", project="proj", include_history=True, config=_CFG)
    assert len(results) == 1
    assert results[0].status == "retired"
    assert results[0].superseded_by == _FAKE_UUID
    assert results[0].valid_to == original.valid_to
    assert results[0].valid_from == original.valid_from
    assert results[0].metadata == original.metadata
    assert not any("UPDATE" in call.args[0] for call in cur.execute.call_args_list)
