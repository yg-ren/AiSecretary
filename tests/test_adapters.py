import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from secretary.adapters.fixture import FixtureDataAdapter

ZONE = ZoneInfo("America/New_York")


def test_email_fixture_parses_fictional_timezone_aware_records(
    fixture_adapter: FixtureDataAdapter,
) -> None:
    emails = fixture_adapter.list_recent_emails(
        datetime(2026, 7, 28, tzinfo=ZONE), datetime(2026, 8, 5, tzinfo=ZONE)
    )

    assert len(emails) == 7
    assert all(email.received_at.utcoffset() is not None for email in emails)
    assert all(email.sender.address.endswith("@example.com") for email in emails)
    assert any(email.requires_reply for email in emails)
    assert any(email.action_due_at is not None for email in emails)
    assert any(email.action_owner is None and email.action_text for email in emails)


def test_calendar_fixture_parses_today_tomorrow_attendees_and_missing_description(
    fixture_adapter: FixtureDataAdapter,
) -> None:
    events = fixture_adapter.list_calendar_events(
        datetime(2026, 8, 4, tzinfo=ZONE), datetime(2026, 8, 6, tzinfo=ZONE)
    )

    assert len(events) == 3
    assert {event.start.astimezone(ZONE).date().isoformat() for event in events} == {
        "2026-08-04",
        "2026-08-05",
    }
    assert any(event.attendees for event in events)
    assert any(event.description is None for event in events)
    assert all(
        event.start.utcoffset() is not None and event.end.utcoffset() is not None
        for event in events
    )


def test_fixture_adapter_filters_requested_windows(fixture_adapter: FixtureDataAdapter) -> None:
    tomorrow = fixture_adapter.list_calendar_events(
        datetime(2026, 8, 5, tzinfo=ZONE), datetime(2026, 8, 6, tzinfo=ZONE)
    )

    assert [event.id for event in tomorrow] == ["event-tomorrow-001"]


def test_fixture_adapter_rejects_naive_datetime(tmp_path: Path) -> None:
    emails_path = tmp_path / "emails.json"
    emails_path.write_text(
        json.dumps(
            [
                {
                    "id": "invalid-email",
                    "subject": "Invalid timestamp",
                    "sender": {"address": "fixture@example.com"},
                    "received_at": "2026-08-04T09:00:00",
                }
            ]
        ),
        encoding="utf-8",
    )
    calendar_path = tmp_path / "calendar.json"
    calendar_path.write_text("[]", encoding="utf-8")
    adapter = FixtureDataAdapter(emails_path, calendar_path)

    with pytest.raises(ValidationError):
        adapter.list_recent_emails(
            datetime(2026, 8, 4, tzinfo=ZONE), datetime(2026, 8, 5, tzinfo=ZONE)
        )


def test_fixture_adapter_reports_malformed_json(tmp_path: Path) -> None:
    emails_path = tmp_path / "emails.json"
    emails_path.write_text("not json", encoding="utf-8")
    calendar_path = tmp_path / "calendar.json"
    calendar_path.write_text("[]", encoding="utf-8")

    with pytest.raises(ValueError, match="invalid JSON fixture"):
        FixtureDataAdapter(emails_path, calendar_path).list_recent_emails(
            datetime(2026, 8, 4, tzinfo=ZONE), datetime(2026, 8, 5, tzinfo=ZONE)
        )
