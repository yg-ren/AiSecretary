from collections.abc import Sequence
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from secretary.adapters.base import SecretaryDataAdapter
from secretary.adapters.fixture import FixtureDataAdapter
from secretary.analyzer import RuleBasedSecretaryAnalyzer
from secretary.brief import generate_daily_brief, render_markdown
from secretary.config import SecretarySettings
from secretary.models import CalendarEvent, EmailMessage

ZONE = ZoneInfo("America/New_York")
TARGET_DATE = date(2026, 8, 4)


class StaticAdapter(SecretaryDataAdapter):
    def __init__(
        self,
        emails: Sequence[EmailMessage] = (),
        events: Sequence[CalendarEvent] = (),
    ) -> None:
        self._emails = list(emails)
        self._events = list(events)

    def list_recent_emails(self, start: datetime, end: datetime) -> list[EmailMessage]:
        return self._emails

    def list_calendar_events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
        return self._events


def test_specified_date_generates_stable_brief(
    settings: SecretarySettings,
    fixed_now: datetime,
) -> None:
    first = generate_daily_brief(settings, TARGET_DATE, clock=lambda: fixed_now)
    second = generate_daily_brief(settings, TARGET_DATE, clock=lambda: fixed_now)

    assert first == second
    assert first.target_date == TARGET_DATE
    assert first.generated_at == fixed_now
    assert render_markdown(first).startswith("# AiSecretary 日报 - 2026-08-04")


def test_default_date_uses_configured_timezone(
    settings: SecretarySettings,
) -> None:
    utc_now = datetime(2026, 8, 5, 2, 0, tzinfo=UTC)

    brief = generate_daily_brief(settings, clock=lambda: utc_now)

    assert brief.target_date == TARGET_DATE
    assert brief.generated_at.tzinfo == ZONE


def test_no_emails_still_generates_complete_brief(
    settings: SecretarySettings,
    fixture_adapter: FixtureDataAdapter,
    fixed_now: datetime,
) -> None:
    events = fixture_adapter.list_calendar_events(
        datetime(2026, 8, 4, tzinfo=ZONE), datetime(2026, 8, 5, tzinfo=ZONE)
    )
    brief = generate_daily_brief(
        settings,
        TARGET_DATE,
        clock=lambda: fixed_now,
        adapter=StaticAdapter(events=events),
    )
    markdown = render_markdown(brief)

    assert "暂无需要关注的邮件。" in markdown
    assert "## 今日会议" in markdown
    assert "## 信息不足或无法确认的内容" in markdown


def test_no_meetings_still_generates_complete_brief(
    settings: SecretarySettings,
    fixture_adapter: FixtureDataAdapter,
    fixed_now: datetime,
) -> None:
    emails = fixture_adapter.list_recent_emails(
        datetime(2026, 7, 28, tzinfo=ZONE), datetime(2026, 8, 5, tzinfo=ZONE)
    )
    brief = generate_daily_brief(
        settings,
        TARGET_DATE,
        clock=lambda: fixed_now,
        adapter=StaticAdapter(emails=emails),
    )
    markdown = render_markdown(brief)

    assert "今日暂无会议。" in markdown
    assert "## 候选待办" in markdown
    assert "## 潜在风险" in markdown


def test_duplicate_candidate_tasks_merge_sources(
    settings: SecretarySettings,
    fixed_now: datetime,
) -> None:
    brief = generate_daily_brief(settings, TARGET_DATE, clock=lambda: fixed_now)
    matches = [task for task in brief.candidate_tasks if "季度预算草案" in task.text]

    assert len(matches) == 1
    assert {source.source_id for source in matches[0].sources} == {
        "email-duplicate-001",
        "email-duplicate-002",
    }


def test_missing_deadline_and_owner_are_not_invented(
    settings: SecretarySettings,
    fixed_now: datetime,
) -> None:
    brief = generate_daily_brief(settings, TARGET_DATE, clock=lambda: fixed_now)
    task = next(task for task in brief.candidate_tasks if task.text == "整理合作需求")

    assert task.due_at is None
    assert task.owner is None
    assert task.owner_needs_confirmation is True
    assert any("需确认负责人" in item.text for item in brief.uncertainties)
    assert any("未设置截止日期" in item.text for item in brief.uncertainties)


def test_markdown_contains_required_sections_classifications_and_sources(
    settings: SecretarySettings,
    fixed_now: datetime,
) -> None:
    markdown = render_markdown(generate_daily_brief(settings, TARGET_DATE, clock=lambda: fixed_now))
    headings = (
        "今日会议",
        "会前准备",
        "需要关注的邮件",
        "候选待办",
        "等待他人的事项",
        "潜在风险",
        "信息不足或无法确认的内容",
    )

    assert all(f"## {heading}" in markdown for heading in headings)
    assert "【来源事实】" in markdown
    assert "【提取行动｜候选待办】" in markdown
    assert "【程序建议】" in markdown
    assert "【不确定】" in markdown
    assert "来源：邮件《Atlas 预算确认》" in markdown
    assert "来源：日历《Atlas 方案评审》" in markdown


def test_timezone_selects_event_by_configured_local_date(fixed_now: datetime) -> None:
    event = CalendarEvent(
        id="event-cross-zone",
        subject="跨时区示例会议",
        start=datetime(2026, 8, 5, 0, 30, tzinfo=UTC),
        end=datetime(2026, 8, 5, 1, 0, tzinfo=UTC),
    )
    brief = RuleBasedSecretaryAnalyzer().analyze([], [event], TARGET_DATE, ZONE, fixed_now)

    assert len(brief.meetings) == 1
    assert "20:30-21:00" in brief.meetings[0].text
