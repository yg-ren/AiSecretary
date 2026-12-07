import json
from datetime import datetime
from pathlib import Path

from pydantic import TypeAdapter

from secretary.slack.models import SlackChannel, SlackMessage, SlackUser, SlackWorkspace

WORKSPACE_LIST = TypeAdapter(list[SlackWorkspace])
CHANNEL_LIST = TypeAdapter(list[SlackChannel])
USER_LIST = TypeAdapter(list[SlackUser])
MESSAGE_LIST = TypeAdapter(list[SlackMessage])


class FixtureSlackAdapter:
    def __init__(
        self,
        workspace_path: Path,
        users_path: Path,
        channels_path: Path,
        messages_path: Path,
    ) -> None:
        self._workspace_path = workspace_path
        self._users_path = users_path
        self._channels_path = channels_path
        self._messages_path = messages_path

    def list_workspaces(self) -> list[SlackWorkspace]:
        return self._load(self._workspace_path, WORKSPACE_LIST)

    def list_channels(self, workspace_id: str | None = None) -> list[SlackChannel]:
        channels = self._load(self._channels_path, CHANNEL_LIST)
        return sorted(
            (
                channel
                for channel in channels
                if workspace_id is None or channel.workspace_id == workspace_id
            ),
            key=lambda channel: (channel.name, channel.id),
        )

    def list_users(self, workspace_id: str | None = None) -> list[SlackUser]:
        users = self._load(self._users_path, USER_LIST)
        return sorted(
            (user for user in users if workspace_id is None or user.workspace_id == workspace_id),
            key=lambda user: (user.display_name, user.id),
        )

    def list_messages(
        self,
        start: datetime,
        end: datetime,
        channel_ids: tuple[str, ...] | None = None,
    ) -> list[SlackMessage]:
        self._validate_range(start, end)
        allowed = set(channel_ids) if channel_ids is not None else None
        messages = [
            item.model_copy(update={"synthetic": True})
            for item in self._load(self._messages_path, MESSAGE_LIST)
        ]
        return sorted(
            (
                message
                for message in messages
                if start <= message.effective_at < end
                and (allowed is None or message.channel_id in allowed)
            ),
            key=lambda message: (message.effective_at, message.id),
        )

    def list_thread_replies(self, thread_root_id: str) -> list[SlackMessage]:
        messages = [
            item.model_copy(update={"synthetic": True})
            for item in self._load(self._messages_path, MESSAGE_LIST)
        ]
        return sorted(
            (message for message in messages if message.thread_root_id == thread_root_id),
            key=lambda message: (message.effective_at, message.id),
        )

    @staticmethod
    def _validate_range(start: datetime, end: datetime) -> None:
        if start.tzinfo is None or start.utcoffset() is None:
            raise ValueError("Slack range start must be timezone-aware")
        if end.tzinfo is None or end.utcoffset() is None:
            raise ValueError("Slack range end must be timezone-aware")
        if end <= start:
            raise ValueError("Slack range end must be after start")

    @staticmethod
    def _load(path: Path, adapter: TypeAdapter) -> list:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSON Slack fixture: {path}") from exc
        return adapter.validate_python(payload)
