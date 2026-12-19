"""SQLite-backed durable run queue, event log and status store.

A single SQLite file with WAL mode keeps the default deployment
self-contained (no extra service) while surviving API process restarts. Every
state transition is transactional, so a recovered process can safely requeue
runs that were marked ``running`` when the previous process died.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

TERMINAL_STATUSES = frozenset({"done", "failed", "cancelled", "timeout", "error"})


class RunStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA synchronous = NORMAL")
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS runs (
                        run_id TEXT PRIMARY KEY,
                        task TEXT NOT NULL,
                        project_name TEXT NOT NULL,
                        request_id TEXT,
                        status TEXT NOT NULL,
                        cancel_requested INTEGER NOT NULL DEFAULT 0,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL,
                        started_at REAL,
                        finished_at REAL,
                        attempts INTEGER NOT NULL DEFAULT 0,
                        worker_id TEXT,
                        tests_passed INTEGER,
                        iteration INTEGER,
                        fix_attempts INTEGER,
                        error TEXT,
                        result_json TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_runs_status_created
                        ON runs(status, created_at);
                    CREATE TABLE IF NOT EXISTS events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        run_id TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        event_json TEXT NOT NULL,
                        FOREIGN KEY(run_id) REFERENCES runs(run_id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS idx_events_run_id
                        ON events(run_id, id);
                    """
                )
                columns = {row["name"] for row in conn.execute("PRAGMA table_info(runs)").fetchall()}
                if "request_id" not in columns:
                    conn.execute("ALTER TABLE runs ADD COLUMN request_id TEXT")
                conn.commit()
            finally:
                conn.close()

    @staticmethod
    def _row_to_run(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        data = dict(row)
        data["cancel_requested"] = bool(data.get("cancel_requested"))
        data["tests_passed"] = None if data.get("tests_passed") is None else bool(data.get("tests_passed"))
        result_json = data.pop("result_json", None)
        data["result"] = json.loads(result_json) if result_json else None
        return data

    def create_run(
        self,
        task: str,
        project_name: str,
        *,
        run_id: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        rid = run_id or uuid.uuid4().hex
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO runs (
                        run_id, task, project_name, request_id, status,
                        cancel_requested, created_at, updated_at, attempts
                    ) VALUES (?, ?, ?, ?, 'queued', 0, ?, ?, 0)
                    """,
                    (rid, task, project_name, request_id, now, now),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_run(rid) or {}

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
                return self._row_to_run(row)
            finally:
                conn.close()

    def list_runs(self, *, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 200))
        with self._lock:
            conn = self._connect()
            try:
                if status:
                    rows = conn.execute(
                        "SELECT * FROM runs WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                        (status, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)
                    ).fetchall()
                return [self._row_to_run(row) or {} for row in rows]
            finally:
                conn.close()

    def claim_next_queued(self, *, worker_id: str | None = None) -> dict[str, Any] | None:
        """Atomically move the oldest queued run to running and return it."""
        now = time.time()
        wid = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    """
                    SELECT * FROM runs
                    WHERE status = 'queued' AND cancel_requested = 0
                    ORDER BY created_at ASC, rowid ASC
                    LIMIT 1
                    """
                ).fetchone()
                if row is None:
                    conn.commit()
                    return None
                run_id = row["run_id"]
                conn.execute(
                    """
                    UPDATE runs
                    SET status = 'running',
                        started_at = COALESCE(started_at, ?),
                        updated_at = ?,
                        attempts = attempts + 1,
                        worker_id = ?
                    WHERE run_id = ? AND status = 'queued'
                    """,
                    (now, now, wid, run_id),
                )
                updated = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
                conn.commit()
                return self._row_to_run(updated)
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def append_event(self, run_id: str, event: dict[str, Any]) -> int:
        payload = {**event, "run_id": run_id}
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "INSERT INTO events (run_id, created_at, event_json) VALUES (?, ?, ?)",
                    (run_id, time.time(), json.dumps(payload, default=str)),
                )
                conn.commit()
                return int(cur.lastrowid or 0)
            finally:
                conn.close()

    def list_events(
        self, run_id: str, *, after_id: int = 0, limit: int = 1000
    ) -> list[tuple[int, dict[str, Any]]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, event_json FROM events
                    WHERE run_id = ? AND id > ?
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (run_id, after_id, max(1, min(int(limit), 5000))),
                ).fetchall()
                return [(int(row["id"]), json.loads(row["event_json"])) for row in rows]
            finally:
                conn.close()

    def update_progress(
        self,
        run_id: str,
        *,
        iteration: int | None = None,
        fix_attempts: int | None = None,
        tests_passed: bool | None = None,
        error: str | None = None,
    ) -> None:
        fields: list[str] = ["updated_at = ?"]
        values: list[Any] = [time.time()]
        if iteration is not None:
            fields.append("iteration = ?")
            values.append(int(iteration))
        if fix_attempts is not None:
            fields.append("fix_attempts = ?")
            values.append(int(fix_attempts))
        if tests_passed is not None:
            fields.append("tests_passed = ?")
            values.append(1 if tests_passed else 0)
        if error is not None:
            fields.append("error = ?")
            values.append(error[:2000])
        values.append(run_id)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    f"UPDATE runs SET {', '.join(fields)} WHERE run_id = ?",
                    values,
                )
                conn.commit()
            finally:
                conn.close()

    def request_cancel(self, run_id: str) -> dict[str, Any] | None:
        """Persist a cancel request; queued runs are cancelled immediately."""
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
                if row is None:
                    conn.commit()
                    return None
                if row["status"] in TERMINAL_STATUSES:
                    conn.commit()
                    return self._row_to_run(row)
                if row["status"] == "queued":
                    conn.execute(
                        """
                        UPDATE runs
                        SET cancel_requested = 1, status = 'cancelled',
                            finished_at = ?, updated_at = ?
                        WHERE run_id = ? AND status = 'queued'
                        """,
                        (now, now, run_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE runs
                        SET cancel_requested = 1, updated_at = ?
                        WHERE run_id = ?
                        """,
                        (now, run_id),
                    )
                updated = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
                conn.commit()
                return self._row_to_run(updated)
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def finish_run(
        self,
        run_id: str,
        status: str,
        *,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> bool:
        """Mark a non-terminal run terminal exactly once."""
        now = time.time()
        result_json = json.dumps(result, default=str) if result is not None else None
        iteration = result.get("iteration") if isinstance(result, dict) else None
        fix_attempts = result.get("fix_attempts") if isinstance(result, dict) else None
        tests_passed = result.get("tests_passed") if isinstance(result, dict) else None
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    UPDATE runs
                    SET status = ?, updated_at = ?, finished_at = ?,
                        result_json = ?, error = ?,
                        iteration = COALESCE(?, iteration),
                        fix_attempts = COALESCE(?, fix_attempts),
                        tests_passed = COALESCE(?, tests_passed)
                    WHERE run_id = ?
                      AND status NOT IN ('done', 'failed', 'cancelled', 'timeout', 'error')
                    """,
                    (
                        status,
                        now,
                        now,
                        result_json,
                        (error or "")[:2000] or None,
                        iteration,
                        fix_attempts,
                        None if tests_passed is None else (1 if tests_passed else 0),
                        run_id,
                    ),
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def recover_interrupted(self) -> list[dict[str, Any]]:
        """Requeue runs left running by a dead process (checkpoints resume them)."""
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                rows = conn.execute("SELECT * FROM runs WHERE status = 'running'").fetchall()
                if rows:
                    conn.execute(
                        """
                        UPDATE runs
                        SET status = CASE WHEN cancel_requested = 1 THEN 'cancelled' ELSE 'queued' END,
                            worker_id = NULL,
                            finished_at = CASE WHEN cancel_requested = 1 THEN ? ELSE finished_at END,
                            updated_at = ?
                        WHERE status = 'running'
                        """,
                        (now, now),
                    )
                conn.commit()
                recovered = [
                    self._row_to_run(
                        conn.execute("SELECT * FROM runs WHERE run_id = ?", (row["run_id"],)).fetchone()
                    )
                    or {}
                    for row in rows
                ]
                return recovered
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def is_cancel_requested(self, run_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT cancel_requested FROM runs WHERE run_id = ?", (run_id,)).fetchone()
                return bool(row and row["cancel_requested"])
            finally:
                conn.close()

    def has_done_event(self, run_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT event_json FROM events WHERE run_id = ? ORDER BY id DESC LIMIT 50",
                    (run_id,),
                ).fetchall()
                return any(json.loads(row["event_json"]).get("node") == "done" for row in rows)
            finally:
                conn.close()

    def status_counts(self) -> dict[str, int]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT status, COUNT(*) AS count FROM runs GROUP BY status").fetchall()
                return {str(row["status"]): int(row["count"]) for row in rows}
            finally:
                conn.close()
