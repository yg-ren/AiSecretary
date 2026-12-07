from datetime import datetime
from typing import Protocol, runtime_checkable

from secretary.slack.models import SlackChannel, SlackMessage, SlackUser, SlackWorkspace


@runtime_checkable
class SlackDataAdapter(Protocol):
    def list_workspaces(self) -> list[SlackWorkspace]: ...

    def list_channels(self, workspace_id: str | None = None) -> list[SlackChannel]: ...

    def list_users(self, workspace_id: str | None = None) -> list[SlackUser]: ...

    def list_messages(
        self,
        start: datetime,
        end: datetime,
        channel_ids: tuple[str, ...] | None = None,
    ) -> list[SlackMessage]: ...

    def list_thread_replies(self, thread_root_id: str) -> list[SlackMessage]: ...
