from datetime import datetime
from typing import Protocol, runtime_checkable

from secretary.models import CalendarEvent, EmailMessage


@runtime_checkable
class SecretaryDataAdapter(Protocol):
    def list_recent_emails(self, start: datetime, end: datetime) -> list[EmailMessage]: ...

    def list_calendar_events(self, start: datetime, end: datetime) -> list[CalendarEvent]: ...
