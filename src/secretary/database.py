import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from secretary.slack.models import (
    SlackBrief,
    SlackDecision,
    SlackDiscussion,
    SlackMessageCacheState,
    SlackSyncState,
    SlackWaitingItem,
)

APPLICATION_ID = 0x41495345

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS slack_sync_state (
    workspace_id TEXT PRIMARY KEY,
    cursor TEXT NOT NULL,
    last_read_at TEXT NOT NULL
)""",
    """CREATE TABLE IF NOT EXISTS slack_message_state (
    message_id TEXT PRIMARY KEY,
    channel_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
)""",
    """CREATE INDEX IF NOT EXISTS idx_slack_message_state_expiry
ON slack_message_state (expires_at, message_id)""",
    """CREATE TABLE IF NOT EXISTS slack_discussions (
    id TEXT PRIMARY KEY,
    channel_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    last_effective_update_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
)""",
    """CREATE TABLE IF NOT EXISTS slack_decisions (
    id TEXT PRIMARY KEY,
    channel_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    decided_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
)""",
    """CREATE TABLE IF NOT EXISTS slack_waiting_items (
    id TEXT PRIMARY KEY,
    channel_id TEXT NOT NULL,
    thread_id TEXT NOT NULL,
    waiting_since TEXT NOT NULL,
    payload_json TEXT NOT NULL
)""",
)


def _utc_iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


class SlackRepository:
    def __init__(self, path: Path) -> None:
        self.path = path

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            marker = connection.execute("PRAGMA application_id").fetchone()[0]
            occupied = connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            if marker != APPLICATION_ID and (marker or occupied):
                raise ValueError("Choose a new file or an existing AiSecretary demo database.")
            for statement in SCHEMA:
                connection.execute(statement)
            connection.execute(f"PRAGMA application_id = {APPLICATION_ID}")

    def save_brief(
        self,
        brief: SlackBrief,
        message_states: list[SlackMessageCacheState],
        sync_state: SlackSyncState,
    ) -> None:
        self.initialize()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO slack_sync_state (workspace_id, cursor, last_read_at)
                VALUES (?, ?, ?)
                """,
                (sync_state.workspace_id, sync_state.cursor, _utc_iso(sync_state.last_read_at)),
            )
            connection.executemany(
                """
                INSERT OR REPLACE INTO slack_message_state (
                    message_id, channel_id, observed_at, expires_at
                ) VALUES (?, ?, ?, ?)
                """,
                [
                    (
                        state.message_id,
                        state.channel_id,
                        _utc_iso(state.observed_at),
                        _utc_iso(state.expires_at),
                    )
                    for state in message_states
                ],
            )
            for discussion in brief.discussions:
                connection.execute(
                    """
                    INSERT OR REPLACE INTO slack_discussions (
                        id, channel_id, thread_id, last_effective_update_at, payload_json
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        discussion.id,
                        discussion.channel_id,
                        discussion.thread_id,
                        _utc_iso(discussion.last_effective_update_at),
                        discussion.model_dump_json(),
                    ),
                )
            for decision in brief.decisions:
                connection.execute(
                    """
                    INSERT OR REPLACE INTO slack_decisions (
                        id, channel_id, thread_id, decided_at, payload_json
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        decision.id,
                        decision.channel_id,
                        decision.thread_id,
                        _utc_iso(decision.decided_at),
                        decision.model_dump_json(),
                    ),
                )
            for item in brief.waiting_items:
                connection.execute(
                    """
                    INSERT OR REPLACE INTO slack_waiting_items (
                        id, channel_id, thread_id, waiting_since, payload_json
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        item.id,
                        item.channel_id,
                        item.thread_id,
                        _utc_iso(item.waiting_since),
                        item.model_dump_json(),
                    ),
                )

    def list_discussions(self) -> list[SlackDiscussion]:
        return self._list_models(
            "SELECT payload_json FROM slack_discussions ORDER BY last_effective_update_at, id",
            SlackDiscussion,
        )

    def list_decisions(self) -> list[SlackDecision]:
        return self._list_models(
            "SELECT payload_json FROM slack_decisions ORDER BY decided_at, id", SlackDecision
        )

    def list_waiting_items(self) -> list[SlackWaitingItem]:
        return self._list_models(
            "SELECT payload_json FROM slack_waiting_items ORDER BY waiting_since, id",
            SlackWaitingItem,
        )

    def list_message_states(self) -> list[SlackMessageCacheState]:
        self.initialize()
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM slack_message_state ORDER BY observed_at, message_id"
            ).fetchall()
        return [
            SlackMessageCacheState(
                message_id=row["message_id"],
                channel_id=row["channel_id"],
                observed_at=row["observed_at"],
                expires_at=row["expires_at"],
            )
            for row in rows
        ]

    def get_sync_state(self, workspace_id: str) -> SlackSyncState | None:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM slack_sync_state WHERE workspace_id = ?", (workspace_id,)
            ).fetchone()
        if row is None:
            return None
        return SlackSyncState(
            workspace_id=row["workspace_id"],
            cursor=row["cursor"],
            last_read_at=row["last_read_at"],
        )

    def schema_version(self) -> int:
        self.initialize()
        with self._connect() as connection:
            return int(connection.execute("PRAGMA user_version").fetchone()[0])

    def _list_models(self, query: str, model: type) -> list:
        self.initialize()
        with self._connect() as connection:
            rows = connection.execute(query).fetchall()
        return [model.model_validate_json(row["payload_json"]) for row in rows]

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
