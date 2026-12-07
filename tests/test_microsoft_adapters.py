from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from secretary.brief import generate_daily_brief, render_markdown
from secretary.config import SecretarySettings
from secretary.errors import GraphInvalidResponseError
from secretary.microsoft.adapters import MicrosoftCalendarAdapter, MicrosoftMailAdapter
from secretary.microsoft.runtime import MicrosoftDataAdapter

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
ZONE = ZoneInfo("America/New_York")
DAY_START = datetime(2026, 8, 4, tzinfo=ZONE)
DAY_END = datetime(2026, 8, 5, tzinfo=ZONE)


class FakeGraphClient:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, Mapping[str, str] | None, Mapping[str, str] | None]] = []

    def get_json(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        self.calls.append((url, params, headers))
        return self.responses.pop(0)


def email_record(identifier: str = "mail-001", received: str = "2026-08-04T13:00:00Z") -> dict:
    return {
        "id": identifier,
        "conversationId": "conversation-001",
        "subject": "Fictional launch note",
        "sender": {"emailAddress": {"name": "Alex Example", "address": "alex@example.com"}},
        "toRecipients": [
            {"emailAddress": {"name": "Casey Example", "address": "casey@example.com"}}
        ],
        "receivedDateTime": received,
        "importance": "high",
        "isRead": False,
        "bodyPreview": "Fictional preview only.",
        "webLink": "https://outlook.example.invalid/mail/item",
    }


def event_record(
    identifier: str = "event-001",
    *,
    start: str = "2026-08-04T13:00:00.0000000",
    end: str = "2026-08-04T14:00:00.0000000",
    all_day: bool = False,
    cancelled: bool = False,
) -> dict:
    return {
        "id": identifier,
        "iCalUId": f"ical-{identifier}",
        "changeKey": "version-fixture",
        "subject": "Fictional planning meeting",
        "start": {"dateTime": start, "timeZone": "UTC"},
        "end": {"dateTime": end, "timeZone": "UTC"},
        "isAllDay": all_day,
        "location": {"displayName": "Example Room"},
        "organizer": {"emailAddress": {"name": "Morgan Example", "address": "morgan@example.com"}},
        "attendees": [
            {
                "emailAddress": {"name": "Taylor Example", "address": "taylor@example.com"},
                "status": {"response": "accepted"},
            }
        ],
        "responseStatus": {"response": "accepted"},
        "onlineMeeting": {"joinUrl": "https://meet.example.invalid/join"},
        "bodyPreview": "Review fictional milestones.",
        "recurrence": {
            "pattern": {"type": "weekly", "interval": 1, "daysOfWeek": ["tuesday"]},
            "range": {
                "type": "endDate",
                "startDate": "2026-08-04",
                "endDate": "2026-09-01",
            },
        },
        "isCancelled": cancelled,
        "webLink": "https://outlook.example.invalid/calendar/item",
    }


def test_mail_graph_json_converts_to_internal_model() -> None:
    client = FakeGraphClient([{"value": [email_record()]}])

    emails = MicrosoftMailAdapter(client, GRAPH_BASE).list_recent_emails(DAY_START, DAY_END)

    assert len(emails) == 1
    email = emails[0]
    assert email.id == "mail-001"
    assert email.conversation_id == "conversation-001"
    assert email.sender.address == "alex@example.com"
    assert email.recipients[0].address == "casey@example.com"
    assert email.received_at.tzinfo is not None
    assert email.importance == "high"
    assert email.is_read is False
    assert client.calls[0][1]["$orderby"] == "receivedDateTime desc"
    assert "body" not in client.calls[0][1]["$select"].split(",")


def test_mail_pagination_uses_next_link_verbatim() -> None:
    next_link = "https://graph.microsoft.com/v1.0/me/messages?$skiptoken=opaque%2Bvalue"
    client = FakeGraphClient(
        [
            {"value": [email_record("mail-001")], "@odata.nextLink": next_link},
            {"value": [email_record("mail-002", "2026-08-04T12:00:00Z")]},
        ]
    )

    emails = MicrosoftMailAdapter(client, GRAPH_BASE).list_recent_emails(DAY_START, DAY_END)

    assert {email.id for email in emails} == {"mail-001", "mail-002"}
    assert client.calls[1][0] == next_link
    assert client.calls[1][1] is None


def test_mail_max_page_limit_stops_with_safe_diagnostic(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = FakeGraphClient(
        [
            {
                "value": [email_record()],
                "@odata.nextLink": "https://graph.microsoft.com/v1.0/next",
            }
        ]
    )

    emails = MicrosoftMailAdapter(client, GRAPH_BASE, max_pages=1).list_recent_emails(
        DAY_START, DAY_END
    )

    assert len(emails) == 1
    assert "max_pages=1" in caplog.text
    assert "Fictional preview only" not in caplog.text


def test_mail_max_item_limit_is_enforced() -> None:
    client = FakeGraphClient([{"value": [email_record("mail-1"), email_record("mail-2")]}])

    emails = MicrosoftMailAdapter(client, GRAPH_BASE, max_messages=1).list_recent_emails(
        DAY_START, DAY_END
    )

    assert [email.id for email in emails] == ["mail-1"]


def test_mail_empty_result_is_valid() -> None:
    assert (
        MicrosoftMailAdapter(FakeGraphClient([{"value": []}]), GRAPH_BASE).list_recent_emails(
            DAY_START, DAY_END
        )
        == []
    )


def test_mail_missing_required_field_is_clear() -> None:
    record = email_record()
    del record["id"]

    with pytest.raises(GraphInvalidResponseError, match="id"):
        MicrosoftMailAdapter(FakeGraphClient([{"value": [record]}]), GRAPH_BASE).list_recent_emails(
            DAY_START, DAY_END
        )


def test_pagination_loop_is_rejected() -> None:
    next_link = "https://graph.microsoft.com/v1.0/repeated"
    client = FakeGraphClient(
        [
            {"value": [], "@odata.nextLink": next_link},
            {"value": [], "@odata.nextLink": next_link},
        ]
    )

    with pytest.raises(GraphInvalidResponseError, match="循环"):
        MicrosoftMailAdapter(client, GRAPH_BASE).list_recent_emails(DAY_START, DAY_END)


def test_pagination_rejects_cross_origin_next_link() -> None:
    client = FakeGraphClient(
        [{"value": [], "@odata.nextLink": "https://untrusted.example.invalid/next"}]
    )

    with pytest.raises(GraphInvalidResponseError, match="来源"):
        MicrosoftMailAdapter(client, GRAPH_BASE).list_recent_emails(DAY_START, DAY_END)


def test_calendar_graph_json_converts_timezone_all_fields_and_recurrence() -> None:
    client = FakeGraphClient([{"value": [event_record()]}])

    events = MicrosoftCalendarAdapter(client, GRAPH_BASE).list_calendar_events(DAY_START, DAY_END)

    event = events[0]
    assert event.id == "event-001"
    assert event.ical_uid == "ical-event-001"
    assert event.change_key == "version-fixture"
    assert event.start == datetime(2026, 8, 4, 13, 0, tzinfo=UTC)
    assert event.start.astimezone(ZONE).hour == 9
    assert event.organizer and event.organizer.address == "morgan@example.com"
    assert event.attendees[0].response_status == "accepted"
    assert event.online_meeting_url == "https://meet.example.invalid/join"
    assert event.recurrence and event.recurrence.pattern_type == "weekly"
    assert client.calls[0][1]["startDateTime"] == "2026-08-04T04:00:00Z"
    assert client.calls[0][2] == {"Prefer": 'outlook.timezone="UTC"'}


def test_calendar_all_day_and_cancelled_events_are_preserved() -> None:
    all_day = event_record(
        "event-all-day",
        start="2026-08-04T00:00:00",
        end="2026-08-05T00:00:00",
        all_day=True,
    )
    cancelled = event_record("event-cancelled", cancelled=True)
    events = MicrosoftCalendarAdapter(
        FakeGraphClient([{"value": [all_day, cancelled]}]), GRAPH_BASE
    ).list_calendar_events(DAY_START, DAY_END)

    assert events[0].is_all_day is True
    assert events[1].is_cancelled is True


def test_calendar_duplicate_instances_are_not_collapsed() -> None:
    first = event_record("instance-001")
    second = event_record(
        "instance-002",
        start="2026-08-04T15:00:00",
        end="2026-08-04T16:00:00",
    )
    second["iCalUId"] = first["iCalUId"]

    events = MicrosoftCalendarAdapter(
        FakeGraphClient([{"value": [first, second]}]), GRAPH_BASE
    ).list_calendar_events(DAY_START, DAY_END)

    assert [event.id for event in events] == ["instance-001", "instance-002"]


def test_calendar_pagination_uses_next_link_verbatim() -> None:
    next_link = "https://graph.microsoft.com/v1.0/me/calendarView?$skiptoken=opaque"
    client = FakeGraphClient(
        [
            {"value": [event_record("event-1")], "@odata.nextLink": next_link},
            {"value": [event_record("event-2")]},
        ]
    )

    events = MicrosoftCalendarAdapter(client, GRAPH_BASE).list_calendar_events(DAY_START, DAY_END)

    assert len(events) == 2
    assert client.calls[1][0] == next_link
    assert client.calls[1][1] is None


def test_calendar_empty_result_is_valid() -> None:
    assert (
        MicrosoftCalendarAdapter(FakeGraphClient([{"value": []}]), GRAPH_BASE).list_calendar_events(
            DAY_START, DAY_END
        )
        == []
    )


def test_normalized_microsoft_data_generates_existing_brief(
    tmp_path: Path,
) -> None:
    mail = MicrosoftMailAdapter(FakeGraphClient([{"value": [email_record()]}]), GRAPH_BASE)
    calendar = MicrosoftCalendarAdapter(
        FakeGraphClient([{"value": [event_record(), event_record("cancelled", cancelled=True)]}]),
        GRAPH_BASE,
    )
    adapter = MicrosoftDataAdapter(mail, calendar, "a***@example.com")
    settings = SecretarySettings(
        database_path=tmp_path / "microsoft.sqlite3",
    )

    brief = generate_daily_brief(
        settings,
        date(2026, 8, 4),
        clock=lambda: datetime(2026, 8, 4, 9, 30, tzinfo=ZONE),
        adapter=adapter,
    )
    markdown = render_markdown(brief)

    assert "Fictional planning meeting" in markdown
    assert "高重要性" in markdown
    assert "尚未阅读" in markdown
    assert "cancelled" not in markdown
    assert brief.meetings[0].sources[0].source_id == "event-001"
    assert brief.attention_emails[0].sources[0].source_id == "mail-001"


def test_microsoft_adapters_expose_no_write_methods() -> None:
    client = FakeGraphClient([])
    mail = MicrosoftMailAdapter(client, GRAPH_BASE)
    calendar = MicrosoftCalendarAdapter(client, GRAPH_BASE)
    combined = MicrosoftDataAdapter(mail, calendar, None)

    forbidden = ("send", "reply", "move", "delete", "create", "update", "accept", "decline")
    assert all(not hasattr(mail, method) for method in forbidden)
    assert all(not hasattr(calendar, method) for method in forbidden)
    assert all(not hasattr(combined, method) for method in forbidden)
