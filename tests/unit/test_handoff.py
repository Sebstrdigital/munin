"""Validation and error behavior for task handoffs."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

import pytest

from munin.core import handoff

_TS = datetime(2026, 11, 14, tzinfo=UTC)
_ROW = ("project", "task/a", "Exact content\n", "active", 1, _TS, _TS)


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch) -> tuple[MagicMock, MagicMock, MagicMock]:
    pool = MagicMock()
    conn = pool.connection.return_value.__enter__.return_value
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchone.return_value = _ROW
    cur.fetchall.return_value = [_ROW]
    monkeypatch.setattr(handoff, "get_pool", MagicMock(return_value=pool))
    return pool, conn, cur




@pytest.mark.parametrize("operation", ["list", "get", "save", "complete"])
@pytest.mark.parametrize("invalid", ["", " \n\t", None, 17])
def test_invalid_project_never_connects(
    monkeypatch: pytest.MonkeyPatch, operation: str, invalid: Any
) -> None:
    get_pool = MagicMock()
    monkeypatch.setattr(handoff, "get_pool", get_pool)
    with pytest.raises(ValueError, match="project"):
        if operation == "list":
            handoff.list_handoffs(invalid)
        elif operation == "get":
            handoff.get_handoff(invalid, "task")
        elif operation == "save":
            handoff.save_handoff(invalid, "task", "content")
        else:
            handoff.complete_handoff(invalid, "task", expected_revision=1)
    get_pool.assert_not_called()


@pytest.mark.parametrize("operation", ["get", "save", "complete"])
@pytest.mark.parametrize("invalid", ["", " \n\t", None, 17])
def test_invalid_task_never_connects(
    monkeypatch: pytest.MonkeyPatch, operation: str, invalid: Any
) -> None:
    get_pool = MagicMock()
    monkeypatch.setattr(handoff, "get_pool", get_pool)
    with pytest.raises(ValueError, match="task_id"):
        if operation == "get":
            handoff.get_handoff("project", invalid)
        elif operation == "save":
            handoff.save_handoff("project", invalid, "content")
        else:
            handoff.complete_handoff("project", invalid, expected_revision=1)
    get_pool.assert_not_called()


@pytest.mark.parametrize("invalid", ["", " \n\t", None, 17])
def test_invalid_content_never_connects(monkeypatch: pytest.MonkeyPatch, invalid: Any) -> None:
    get_pool = MagicMock()
    monkeypatch.setattr(handoff, "get_pool", get_pool)
    with pytest.raises(ValueError, match="content"):
        handoff.save_handoff("project", "task", invalid)
    get_pool.assert_not_called()


@pytest.mark.parametrize("operation", ["save", "complete"])
@pytest.mark.parametrize("invalid", [0, -1, True, False, 1.5, "1"])
def test_invalid_revision_never_connects(
    monkeypatch: pytest.MonkeyPatch, operation: str, invalid: Any
) -> None:
    get_pool = MagicMock()
    monkeypatch.setattr(handoff, "get_pool", get_pool)
    with pytest.raises(ValueError, match="expected_revision"):
        if operation == "save":
            handoff.save_handoff("project", "task", "content", expected_revision=invalid)
        else:
            handoff.complete_handoff("project", "task", expected_revision=invalid)
    get_pool.assert_not_called()


def test_complete_rejects_none_revision(monkeypatch: pytest.MonkeyPatch) -> None:
    get_pool = MagicMock()
    monkeypatch.setattr(handoff, "get_pool", get_pool)
    with pytest.raises(ValueError, match="expected_revision"):
        handoff.complete_handoff("project", "task", expected_revision=None)  # type: ignore[arg-type]
    get_pool.assert_not_called()




def test_database_errors_are_not_reported_as_conflicts(
    db: tuple[MagicMock, MagicMock, MagicMock],
) -> None:
    _, _, cur = db
    cur.execute.side_effect = RuntimeError("database unavailable")
    with pytest.raises(RuntimeError, match="database unavailable"):
        handoff.save_handoff("project", "task", "content")
