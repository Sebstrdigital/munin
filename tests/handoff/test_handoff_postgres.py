"""Opt-in PostgreSQL handoff tests; no embedding server or thoughts mutations.

Set MUNIN_HANDOFF_TEST_DB_URL to a database named munin_test. Each test gets a
unique schema, removed afterward. Production databases are explicitly refused.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any
from uuid import uuid4

import pytest

from munin.core import handoff

_MIGRATION = Path(__file__).resolve().parents[2] / "sql" / "013_handoffs.sql"


@pytest.fixture
def handoff_db(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    url = os.environ.get("MUNIN_HANDOFF_TEST_DB_URL")
    if not url:
        pytest.skip("set MUNIN_HANDOFF_TEST_DB_URL to a dedicated munin_test database")
    psycopg = pytest.importorskip("psycopg")
    psycopg_pool = pytest.importorskip("psycopg_pool")
    schema = f"handoff_test_{uuid4().hex}"
    with psycopg.connect(url, autocommit=True) as admin:
        row = admin.execute("SELECT current_database()").fetchone()
        if row is None or row[0] != "munin_test":
            pytest.fail("refusing handoff tests outside the munin_test database")
        admin.execute(psycopg.sql.SQL("CREATE SCHEMA {}").format(psycopg.sql.Identifier(schema)))
        pool = psycopg_pool.ConnectionPool(
            conninfo=url,
            min_size=1,
            max_size=4,
            kwargs={"options": f"-csearch_path={schema}"},
            open=False,
        )
        try:
            pool.open(wait=True)
            with pool.connection() as conn:
                conn.execute(_MIGRATION.read_text())
            monkeypatch.setattr(handoff, "get_pool", lambda config=None: pool)
            yield pool
        finally:
            pool.close()
            admin.execute(
                psycopg.sql.SQL("DROP SCHEMA {} CASCADE").format(psycopg.sql.Identifier(schema))
            )


def test_exact_project_task_identity_and_content(handoff_db: Any) -> None:
    content = "  Unicode handoff: återuppta\nexact trailing whitespace  \n"
    first = handoff.save_handoff("project", "task", content)
    second = handoff.save_handoff("project", "task-two", content)
    other = handoff.save_handoff("other", "task", "other project")
    assert first.content == content
    assert first.status == "active"
    assert first.revision == 1
    assert first.created_at == first.updated_at
    assert first.created_at.tzinfo is not None
    assert handoff.get_handoff("project", "task") == first
    assert handoff.get_handoff("other", "task") == other
    assert handoff.get_handoff("project", "TASK") is None
    assert handoff.get_handoff("Project", "task") is None
    assert handoff.get_handoff("project", "missing") is None
    assert handoff.list_handoffs("project") == [first, second]
    assert handoff.list_handoffs("absent") == []


def test_complete_retain_resume_and_revision_history(handoff_db: Any) -> None:
    original = handoff.save_handoff("project", "task", "initial")
    completed = handoff.complete_handoff("project", "task", expected_revision=1)
    assert completed.status == "completed"
    assert completed.content == original.content
    assert completed.revision == 2
    assert completed.created_at == original.created_at
    assert completed.updated_at >= original.updated_at
    assert handoff.list_handoffs("project") == []
    assert handoff.list_handoffs("project", include_completed=True) == [completed]
    assert handoff.get_handoff("project", "task") == completed

    resumed = handoff.save_handoff("project", "task", "resumed", expected_revision=2)
    assert resumed.status == "active"
    assert resumed.content == "resumed"
    assert resumed.revision == 3
    assert resumed.created_at == original.created_at
    assert resumed.updated_at >= completed.updated_at
    assert handoff.list_handoffs("project") == [resumed]
    again = handoff.complete_handoff("project", "task", expected_revision=3)
    assert handoff.complete_handoff("project", "task", expected_revision=4).revision == 5
    assert again.revision == 4


def test_existing_create_and_stale_writes_preserve_every_field(handoff_db: Any) -> None:
    original = handoff.save_handoff("project", "task", "original")
    with pytest.raises(handoff.HandoffConflictError):
        handoff.save_handoff("project", "task", "overwrite")
    assert handoff.get_handoff("project", "task") == original
    updated = handoff.save_handoff("project", "task", "updated", expected_revision=1)
    with pytest.raises(handoff.HandoffConflictError):
        handoff.save_handoff("project", "task", "stale", expected_revision=1)
    with pytest.raises(handoff.HandoffConflictError):
        handoff.complete_handoff("project", "task", expected_revision=1)
    assert handoff.get_handoff("project", "task") == updated
    with pytest.raises(handoff.HandoffConflictError):
        handoff.save_handoff("project", "absent", "missing", expected_revision=1)
    with pytest.raises(handoff.HandoffConflictError):
        handoff.complete_handoff("project", "absent", expected_revision=1)
    assert handoff.get_handoff("project", "absent") is None


def _race(
    left: Callable[[], handoff.Handoff], right: Callable[[], handoff.Handoff]
) -> list[handoff.Handoff | handoff.HandoffConflictError]:
    barrier = Barrier(2, timeout=10)

    def run(
        operation: Callable[[], handoff.Handoff],
    ) -> handoff.Handoff | handoff.HandoffConflictError:
        barrier.wait()
        try:
            return operation()
        except handoff.HandoffConflictError as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as executor:
        return list(executor.map(run, [left, right]))


def test_concurrent_creates_have_exactly_one_winner(handoff_db: Any) -> None:
    results = _race(
        lambda: handoff.save_handoff("project", "task", "writer one"),
        lambda: handoff.save_handoff("project", "task", "writer two"),
    )
    winners = [result for result in results if isinstance(result, handoff.Handoff)]
    conflicts = [result for result in results if isinstance(result, handoff.HandoffConflictError)]
    assert len(winners) == len(conflicts) == 1
    assert winners[0].revision == 1
    assert handoff.get_handoff("project", "task") == winners[0]
    assert handoff.list_handoffs("project", include_completed=True) == winners


@pytest.mark.parametrize("complete_right", [False, True])
def test_concurrent_revision_writers_have_exactly_one_winner(
    handoff_db: Any, complete_right: bool
) -> None:
    initial = handoff.save_handoff("project", "task", "initial")
    right = (
        (lambda: handoff.complete_handoff("project", "task", expected_revision=1))
        if complete_right
        else (lambda: handoff.save_handoff("project", "task", "writer two", expected_revision=1))
    )
    results = _race(
        lambda: handoff.save_handoff("project", "task", "writer one", expected_revision=1),
        right,
    )
    winners = [result for result in results if isinstance(result, handoff.Handoff)]
    conflicts = [result for result in results if isinstance(result, handoff.HandoffConflictError)]
    assert len(winners) == len(conflicts) == 1
    assert winners[0].revision == 2
    assert winners[0].created_at == initial.created_at
    assert handoff.get_handoff("project", "task") == winners[0]


def test_migration_is_idempotent_and_retains_handoffs(handoff_db: Any) -> None:
    original = handoff.save_handoff("project", "task", "kept")
    completed = handoff.complete_handoff("project", "task", expected_revision=1)
    with handoff_db.connection() as conn:
        conn.execute(_MIGRATION.read_text())
    assert handoff.get_handoff("project", "task") == completed
    assert completed.created_at == original.created_at


@pytest.mark.parametrize(
    ("column", "invalid"),
    [("status", "archived"), ("revision", 0), ("content", ""), ("project", " "), ("task_id", "")],
)
def test_database_rejects_invalid_handoffs(handoff_db: Any, column: str, invalid: Any) -> None:
    import psycopg

    values = {"project": "project", "task_id": "task", "content": "content", "status": "active",
              "revision": 1}
    values[column] = invalid
    with pytest.raises(psycopg.errors.CheckViolation):
        with handoff_db.connection() as conn:
            conn.execute(
                "INSERT INTO handoffs (project, task_id, content, status, revision) "
                "VALUES (%s, %s, %s, %s, %s)",
                tuple(values.values()),
            )
    assert handoff.list_handoffs("project", include_completed=True) == []


def test_cli_to_mcp_handoff(handoff_db: Any) -> None:
    """A task created through CLI can be resumed through the MCP protocol."""
    import json
    import queue
    import subprocess
    import sys
    import threading

    with handoff_db.connection() as conn:
        schema = conn.execute("SELECT current_schema()").fetchone()[0]
    env = {
        **os.environ,
        "MUNIN_DB_URL": os.environ["MUNIN_HANDOFF_TEST_DB_URL"],
        "PGOPTIONS": f"-csearch_path={schema}",
    }
    cli = [sys.executable, "-c", "from munin.cli.main import app; app()"]
    created = subprocess.run(
        [*cli, "handoff", "save", "task-1", "Next: inspect tests", "--project", "project"],
        env=env, text=True, capture_output=True, check=True, timeout=30,
    )
    assert json.loads(created.stdout)["revision"] == 1

    proc = subprocess.Popen(
        [sys.executable, "-c", "from munin.mcp.server import main; main()"],
        env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True,
    )
    replies: queue.Queue[str] = queue.Queue()
    assert proc.stdin is not None and proc.stdout is not None
    threading.Thread(
        target=lambda: [replies.put(line) for line in proc.stdout], daemon=True
    ).start()

    def request(message: dict[str, Any]) -> dict[str, Any]:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()
        return json.loads(replies.get(timeout=30))

    try:
        request({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                       "clientInfo": {"name": "handoff-test", "version": "1"}},
        })
        notification = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        proc.stdin.write(json.dumps(notification) + "\n")
        proc.stdin.flush()
        result = request({
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "get_handoff",
                       "arguments": {"project": "project", "task_id": "task-1"}},
        })
        item = json.loads(result["result"]["content"][0]["text"])
        assert item["content"] == "Next: inspect tests"
        assert item["revision"] == 1
        result = request({
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "save_handoff",
                       "arguments": {"project": "project", "task_id": "task-1",
                                     "content": "Next: verify", "expected_revision": 1}},
        })
        assert json.loads(result["result"]["content"][0]["text"])["revision"] == 2
    finally:
        proc.terminate()
        proc.wait(timeout=10)

    read_back = subprocess.run(
        [*cli, "handoff", "get", "task-1", "--project", "project"],
        env=env, text=True, capture_output=True, check=True, timeout=30,
    )
    assert json.loads(read_back.stdout)["content"] == "Next: verify"
