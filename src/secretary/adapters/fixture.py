import json
from datetime import datetime
from pathlib import Path

from pydantic import TypeAdapter

from secretary.models import CalendarEvent, EmailMessage

EMAIL_LIST = TypeAdapter(list[EmailMessage])
EVENT_LIST = TypeAdapter(list[CalendarEvent])


class FixtureDataAdapter:
    def __init__(self, emails_path: Path, calendar_path: Path) -> None:
        self._emails_path = emails_path
        self._calendar_path = calendar_path

    def list_recent_emails(self, start: datetime, end: datetime) -> list[EmailMessage]:
        emails = [
            item.model_copy(update={"synthetic": True})
            for item in self._load(self._emails_path, EMAIL_LIST)
        ]
        return sorted(
            (email for email in emails if start <= email.received_at < end),
            key=lambda email: (email.received_at, email.id),
        )

    def list_calendar_events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
        events = [
            item.model_copy(update={"synthetic": True})
            for item in self._load(self._calendar_path, EVENT_LIST)
        ]
        return sorted(
            (event for event in events if event.end > start and event.start < end),
            key=lambda event: (event.start, event.id),
        )

    @staticmethod
    def _load(path: Path, adapter: TypeAdapter) -> list:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSON fixture: {path}") from exc
        return adapter.validate_python(payload)
