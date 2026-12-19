"""SQLite-backed LangGraph checkpoint saver.

LangGraph already ships an in-memory saver for tests, but production runs must
survive process restarts and resume from the last completed node. This saver
implements the public ``BaseCheckpointSaver`` contract on top of SQLite WAL,
using LangGraph's own ``JsonPlusSerializer`` so channel values and pending
writes round-trip identically to the in-memory implementation.
"""

from __future__ import annotations

import random
import sqlite3
import threading
from collections.abc import AsyncIterator, Iterator, Sequence
from pathlib import Path
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    SerializerProtocol,
    get_checkpoint_id,
    get_checkpoint_metadata,
    writes_sort_key,
)


class SqliteCheckpointSaver(BaseCheckpointSaver[str]):
    """Durable LangGraph checkpoints stored in a local SQLite database."""

    def __init__(self, path: str | Path, *, serde: SerializerProtocol | None = None) -> None:
        super().__init__(serde=serde)
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA synchronous = NORMAL")
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS checkpoints (
                        thread_id TEXT NOT NULL,
                        checkpoint_ns TEXT NOT NULL,
                        checkpoint_id TEXT NOT NULL,
                        type TEXT NOT NULL,
                        data BLOB NOT NULL,
                        metadata_type TEXT NOT NULL,
                        metadata BLOB NOT NULL,
                        parent_checkpoint_id TEXT,
                        PRIMARY KEY(thread_id, checkpoint_ns, checkpoint_id)
                    );
                    CREATE TABLE IF NOT EXISTS checkpoint_blobs (
                        thread_id TEXT NOT NULL,
                        checkpoint_ns TEXT NOT NULL,
                        channel TEXT NOT NULL,
                        version TEXT NOT NULL,
                        type TEXT NOT NULL,
                        data BLOB NOT NULL,
                        PRIMARY KEY(thread_id, checkpoint_ns, channel, version)
                    );
                    CREATE TABLE IF NOT EXISTS checkpoint_writes (
                        thread_id TEXT NOT NULL,
                        checkpoint_ns TEXT NOT NULL,
                        checkpoint_id TEXT NOT NULL,
                        task_id TEXT NOT NULL,
                        idx INTEGER NOT NULL,
                        channel TEXT NOT NULL,
                        type TEXT NOT NULL,
                        data BLOB NOT NULL,
                        task_path TEXT NOT NULL DEFAULT '',
                        PRIMARY KEY(thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()

    @staticmethod
    def _dumps(value: Any) -> tuple[str, bytes]:
        return value  # type: ignore[no-any-return]

    def _load_blobs(
        self,
        conn: sqlite3.Connection,
        thread_id: str,
        checkpoint_ns: str,
        versions: ChannelVersions,
    ) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for channel, version in versions.items():
            row = conn.execute(
                """
                SELECT type, data FROM checkpoint_blobs
                WHERE thread_id = ? AND checkpoint_ns = ? AND channel = ? AND version = ?
                """,
                (thread_id, checkpoint_ns, channel, str(version)),
            ).fetchone()
            if row is None or row["type"] == "empty":
                continue
            values[channel] = self.serde.loads_typed((row["type"], bytes(row["data"])))
        return values

    def _ordered_writes(
        self,
        conn: sqlite3.Connection,
        thread_id: str,
        checkpoint_ns: str,
        checkpoint_id: str,
    ) -> list[tuple[str, str, tuple[str, bytes], str]]:
        rows = conn.execute(
            """
            SELECT task_id, channel, type, data, task_path, idx
            FROM checkpoint_writes
            WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?
            """,
            (thread_id, checkpoint_ns, checkpoint_id),
        ).fetchall()
        ordered = [
            (
                row["task_id"],
                row["channel"],
                (row["type"], bytes(row["data"])),
                row["task_path"],
                int(row["idx"]),
            )
            for row in rows
        ]
        ordered.sort(key=lambda item: writes_sort_key(item[3], item[0], item[4]))
        return [(task_id, channel, payload, task_path) for task_id, channel, payload, task_path, _ in ordered]

    def _tuple_from_row(
        self, conn: sqlite3.Connection, row: sqlite3.Row, checkpoint_ns: str
    ) -> CheckpointTuple:
        thread_id = row["thread_id"]
        checkpoint_id = row["checkpoint_id"]
        checkpoint: Checkpoint = self.serde.loads_typed((row["type"], bytes(row["data"])))
        checkpoint = {
            **checkpoint,
            "channel_values": self._load_blobs(
                conn, thread_id, checkpoint_ns, checkpoint["channel_versions"]
            ),
        }
        metadata = self.serde.loads_typed((row["metadata_type"], bytes(row["metadata"])))
        writes = self._ordered_writes(conn, thread_id, checkpoint_ns, checkpoint_id)
        parent_id = row["parent_checkpoint_id"]
        parent_config = (
            {
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": parent_id,
                }
            }
            if parent_id
            else None
        )
        return CheckpointTuple(
            config={
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": checkpoint_id,
                }
            },
            checkpoint=checkpoint,
            metadata=metadata,
            parent_config=parent_config,
            pending_writes=[
                (task_id, channel, self.serde.loads_typed(payload)) for task_id, channel, payload, _ in writes
            ],
        )

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        thread_id = config["configurable"]["thread_id"]
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        checkpoint_id = get_checkpoint_id(config)
        with self._lock:
            conn = self._connect()
            try:
                if checkpoint_id:
                    row = conn.execute(
                        """
                        SELECT * FROM checkpoints
                        WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?
                        """,
                        (thread_id, checkpoint_ns, checkpoint_id),
                    ).fetchone()
                else:
                    row = conn.execute(
                        """
                        SELECT * FROM checkpoints
                        WHERE thread_id = ? AND checkpoint_ns = ?
                        ORDER BY checkpoint_id DESC
                        LIMIT 1
                        """,
                        (thread_id, checkpoint_ns),
                    ).fetchone()
                if row is None:
                    return None
                return self._tuple_from_row(conn, row, checkpoint_ns)
            finally:
                conn.close()

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        thread_id = config["configurable"].get("thread_id") if config else None
        checkpoint_ns = config["configurable"].get("checkpoint_ns") if config else None
        checkpoint_id = get_checkpoint_id(config) if config else None
        before_id = get_checkpoint_id(before) if before else None
        sql = "SELECT * FROM checkpoints"
        clauses: list[str] = []
        params: list[Any] = []
        if thread_id is not None:
            clauses.append("thread_id = ?")
            params.append(thread_id)
        if checkpoint_ns is not None:
            clauses.append("checkpoint_ns = ?")
            params.append(checkpoint_ns)
        if checkpoint_id:
            clauses.append("checkpoint_id = ?")
            params.append(checkpoint_id)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY checkpoint_id DESC"
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(sql, params).fetchall()
                emitted = 0
                for row in rows:
                    if before_id and row["checkpoint_id"] >= before_id:
                        continue
                    if limit is not None and emitted >= limit:
                        break
                    metadata = self.serde.loads_typed((row["metadata_type"], bytes(row["metadata"])))
                    if filter and not all(metadata.get(key) == value for key, value in filter.items()):
                        continue
                    emitted += 1
                    yield self._tuple_from_row(conn, row, row["checkpoint_ns"])
            finally:
                conn.close()

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        thread_id = config["configurable"]["thread_id"]
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        saved = checkpoint.copy()
        values: dict[str, Any] = saved.pop("channel_values")  # type: ignore[misc]
        checkpoint_type, checkpoint_data = self.serde.dumps_typed(saved)
        metadata_type, metadata_data = self.serde.dumps_typed(get_checkpoint_metadata(config, metadata))
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO checkpoints (
                        thread_id, checkpoint_ns, checkpoint_id,
                        type, data, metadata_type, metadata, parent_checkpoint_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        thread_id,
                        checkpoint_ns,
                        checkpoint["id"],
                        checkpoint_type,
                        sqlite3.Binary(checkpoint_data),
                        metadata_type,
                        sqlite3.Binary(metadata_data),
                        config["configurable"].get("checkpoint_id"),
                    ),
                )
                for channel, version in new_versions.items():
                    if channel in values:
                        blob_type, blob_data = self.serde.dumps_typed(values[channel])
                    else:
                        blob_type, blob_data = "empty", b""
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO checkpoint_blobs (
                            thread_id, checkpoint_ns, channel, version, type, data
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            thread_id,
                            checkpoint_ns,
                            channel,
                            str(version),
                            blob_type,
                            sqlite3.Binary(blob_data),
                        ),
                    )
                conn.commit()
            finally:
                conn.close()
        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint["id"],
            }
        }

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        thread_id = config["configurable"]["thread_id"]
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        checkpoint_id = config["configurable"]["checkpoint_id"]
        with self._lock:
            conn = self._connect()
            try:
                for position, (channel, value) in enumerate(writes):
                    idx = WRITES_IDX_MAP.get(channel, position)
                    if idx >= 0:
                        exists = conn.execute(
                            """
                            SELECT 1 FROM checkpoint_writes
                            WHERE thread_id = ? AND checkpoint_ns = ?
                              AND checkpoint_id = ? AND task_id = ? AND idx = ?
                            """,
                            (thread_id, checkpoint_ns, checkpoint_id, task_id, idx),
                        ).fetchone()
                        if exists:
                            continue
                    value_type, value_data = self.serde.dumps_typed(value)
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO checkpoint_writes (
                            thread_id, checkpoint_ns, checkpoint_id,
                            task_id, idx, channel, type, data, task_path
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            thread_id,
                            checkpoint_ns,
                            checkpoint_id,
                            task_id,
                            idx,
                            channel,
                            value_type,
                            sqlite3.Binary(value_data),
                            task_path,
                        ),
                    )
                conn.commit()
            finally:
                conn.close()

    def delete_thread(self, thread_id: str) -> None:
        with self._lock:
            conn = self._connect()
            try:
                for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
                    conn.execute(f"DELETE FROM {table} WHERE thread_id = ?", (thread_id,))
                conn.commit()
            finally:
                conn.close()

    def get_next_version(self, current: str | None, channel: None) -> str:
        del channel
        if current is None:
            current_v = 0
        elif isinstance(current, int):
            current_v = current
        else:
            current_v = int(str(current).split(".")[0])
        next_v = current_v + 1
        next_h = random.random()
        return f"{next_v:032}.{next_h:016}"

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return self.get_tuple(config)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        for item in self.list(config, filter=filter, before=before, limit=limit):
            yield item

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return self.put(config, checkpoint, metadata, new_versions)

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        self.put_writes(config, writes, task_id, task_path)

    async def adelete_thread(self, thread_id: str) -> None:
        self.delete_thread(thread_id)
