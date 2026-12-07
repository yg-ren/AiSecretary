from datetime import date, datetime
from zoneinfo import ZoneInfo

from secretary.database import SlackRepository
from secretary.models import SourceType
from secretary.slack.analyzer import RuleBasedSlackDiscussionAnalyzer
from secretary.slack.fixture import FixtureSlackAdapter
from secretary.slack.models import SlackWaitingKind
from secretary.slack.service import generate_slack_brief, render_slack_brief

ZONE = ZoneInfo("America/New_York")


def _adapter(settings) -> FixtureSlackAdapter:
    return FixtureSlackAdapter(
        settings.slack_workspace_path,
        settings.slack_users_path,
        settings.slack_channels_path,
        settings.slack_messages_path,
    )


def _brief(settings, target: date = date(2026, 8, 3)):
    return generate_slack_brief(
        settings,
        target,
        clock=lambda: datetime(2026, 8, 4, 9, 30, tzinfo=ZONE),
    )


def test_threads_merge_root_and_replies_with_audit_metadata(settings) -> None:
    adapter = _adapter(settings)
    messages = adapter.list_messages(
        datetime(2026, 8, 3, tzinfo=ZONE),
        datetime(2026, 8, 4, tzinfo=ZONE),
    )
    thread = next(
        item
        for item in RuleBasedSlackDiscussionAnalyzer().build_threads(
            messages,
            adapter.list_channels("W-FIX-ORBIT"),
            adapter.list_users("W-FIX-ORBIT"),
        )
        if item.root_message_id == "M-FIX-100"
    )

    assert thread.messages[0].id == "M-FIX-100"
    assert thread.messages[-1].id == "M-FIX-109"
    assert thread.participant_user_ids == ("U-FIX-JULES", "U-FIX-MIRA")
    assert thread.ignored_bot_message_ids == ("M-FIX-106",)
    assert thread.deleted_message_ids == ("M-FIX-108",)
    assert {source.source_id for source in thread.sources} >= {"M-FIX-100", "M-FIX-108"}


def test_public_and_private_discussions_and_cross_day_thread(settings) -> None:
    first_day = _brief(settings)
    second_day = _brief(settings, date(2026, 8, 4))

    assert {item.channel_name for item in first_day.discussions} >= {
        "project-atlas",
        "team-ops",
    }
    assert any(item.channel_name == "leadership-lab" for item in second_day.discussions)
    cross_day = next(
        item for item in second_day.discussions if item.thread_id.endswith("M-FIX-500")
    )
    assert cross_day.started_at.date() == date(2026, 8, 3)
    assert cross_day.ended_at.date() == date(2026, 8, 4)


def test_decisions_proposals_and_bot_noise_are_distinguished(settings) -> None:
    brief = _brief(settings)

    assert {decision.text for decision in brief.decisions} == {"发布检查采用两人复核"}
    assert all("演练" not in decision.text for decision in brief.decisions)
    assert any("提议（尚未决定）" in item.text for item in brief.attention)
    assert brief.ignored_bot_notifications == 2


def test_tasks_are_deduplicated_without_inventing_owner_or_deadline(settings) -> None:
    brief = _brief(settings)
    checklist = next(task for task in brief.candidate_tasks if task.text == "整理 Atlas 发布检查表")
    unknown = next(task for task in brief.candidate_tasks if task.text == "整理 Atlas 演练问题")

    assert {source.source_id for source in checklist.sources} == {"M-FIX-103", "M-FIX-104"}
    assert checklist.owner == "Lin Example"
    assert checklist.due_at == datetime(2026, 8, 5, 12, tzinfo=ZONE)
    assert unknown.owner is None and unknown.owner_needs_confirmation
    assert unknown.due_at is None
    assert any("Possible duplicate across sources" in item.text for item in brief.uncertainties)


def test_mentions_waiting_and_unresolved_questions_use_configured_id(settings) -> None:
    brief = _brief(settings)
    kinds = {item.kind for item in brief.waiting_items}
    checklist_commitments = [
        item for item in brief.waiting_items if item.text == "当前用户承诺：整理 Atlas 发布检查表"
    ]

    assert [mention.message_id for mention in brief.mentions] == ["M-FIX-200"]
    assert kinds >= {
        SlackWaitingKind.FOR_CURRENT_USER,
        SlackWaitingKind.CURRENT_USER_COMMITMENT,
        SlackWaitingKind.FOR_OTHER_PERSON,
    }
    assert {item.id for item in brief.unresolved_questions} >= {
        "question-M-FIX-200",
        "question-M-FIX-400",
    }
    assert len(checklist_commitments) == 1
    assert {source.source_id for source in checklist_commitments[0].sources} == {
        "M-FIX-103",
        "M-FIX-104",
    }


def test_edited_text_is_current_and_deleted_message_adds_no_content(settings) -> None:
    output = render_slack_brief(_brief(settings))

    assert "把虚构演练安排在周四" in output
    assert "M-FIX-108" in output
    assert "已删除消息" not in output


def test_empty_channel_and_empty_message_input_render_complete_brief(settings) -> None:
    empty_channel = generate_slack_brief(
        settings,
        date(2026, 8, 3),
        channel_name="empty-lab",
        clock=lambda: datetime(2026, 8, 4, 9, 30, tzinfo=ZONE),
    )
    output = render_slack_brief(empty_channel)

    assert empty_channel.discussions == ()
    for heading in (
        "需要你关注",
        "最近讨论",
        "明确决定",
        "候选待办",
        "等待他人",
        "未解决问题",
        "信息不足",
        "被忽略的自动通知数量",
    ):
        assert f"## {heading}" in output
    assert "暂无最近讨论。" in output


def test_slack_sources_remain_traceable_in_models_and_sqlite(settings) -> None:
    brief = _brief(settings)
    repository = SlackRepository(settings.database_path)

    assert all(
        source.source_type == SourceType.SLACK
        for discussion in brief.discussions
        for source in discussion.sources
    )
    assert repository.list_discussions()[0].sources
