from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from secretary.config import SecretarySettings
from secretary.database import SlackRepository
from secretary.errors import SlackConfigurationError
from secretary.models import BriefItemKind, CandidateTask, SourceReference
from secretary.slack.analyzer import RuleBasedSlackDiscussionAnalyzer, SlackDiscussionAnalyzer
from secretary.slack.base import SlackDataAdapter
from secretary.slack.fixture import FixtureSlackAdapter
from secretary.slack.models import (
    SlackBrief,
    SlackBriefItem,
    SlackChannel,
    SlackConfidence,
    SlackDecision,
    SlackDiscussion,
    SlackMessageCacheState,
    SlackSyncState,
    SlackWaitingItem,
    SlackWaitingKind,
)

Clock = Callable[[], datetime]

KIND_LABELS = {
    BriefItemKind.FACT: "来源事实",
    BriefItemKind.ACTION: "候选行动",
    BriefItemKind.SUGGESTION: "建议或提议",
    BriefItemKind.UNCERTAIN: "不确定",
}
CONFIDENCE_LABELS = {
    SlackConfidence.CONFIRMED: "已确认",
    SlackConfidence.CANDIDATE: "候选",
    SlackConfidence.UNCERTAIN: "不确定",
}
WAITING_LABELS = {
    SlackWaitingKind.FOR_CURRENT_USER: "等待当前用户",
    SlackWaitingKind.CURRENT_USER_COMMITMENT: "当前用户承诺",
    SlackWaitingKind.FOR_OTHER_PERSON: "等待他人",
}


def build_slack_adapter(settings: SecretarySettings) -> SlackDataAdapter:
    return FixtureSlackAdapter(
        settings.slack_workspace_path,
        settings.slack_users_path,
        settings.slack_channels_path,
        settings.slack_messages_path,
    )


def require_slack_current_user(settings: SecretarySettings) -> str:
    if not settings.slack_current_user_id:
        raise SlackConfigurationError(
            "Slack mentions/waiting 需要设置 SLACK_CURRENT_USER_ID；不要通过姓名猜测。"
        )
    return settings.slack_current_user_id


def generate_slack_brief(
    settings: SecretarySettings,
    target_date: date | None = None,
    *,
    since: timedelta | None = None,
    channel_name: str | None = None,
    clock: Clock | None = None,
    adapter: SlackDataAdapter | None = None,
    analyzer: SlackDiscussionAnalyzer | None = None,
    repository: SlackRepository | None = None,
) -> SlackBrief:
    timezone = settings.timezone_info
    now = (clock or (lambda: datetime.now(timezone)))()
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Slack clock must return a timezone-aware datetime")
    local_now = now.astimezone(timezone)
    if target_date is not None:
        window_start = datetime.combine(target_date, time.min, tzinfo=timezone)
        window_end = window_start + timedelta(days=1)
    else:
        window_end = local_now
        window_start = window_end - (since or timedelta(hours=settings.slack_sync_lookback_hours))

    data_adapter = adapter or build_slack_adapter(settings)
    workspaces = data_adapter.list_workspaces()
    if len(workspaces) != 1:
        raise SlackConfigurationError("Slack fixture 必须包含且仅包含一个 workspace。")
    workspace = workspaces[0]
    channels = data_adapter.list_channels(workspace.id)
    channels = _allowed_channels(channels, settings.slack_allowed_channels)
    if channel_name:
        channels = [channel for channel in channels if channel.name == channel_name]
        if not channels:
            raise SlackConfigurationError(f"找不到允许的 Slack fixture 频道：{channel_name}")
    users = data_adapter.list_users(workspace.id)
    if settings.slack_current_user_id and settings.slack_current_user_id not in {
        user.id for user in users
    }:
        raise SlackConfigurationError("SLACK_CURRENT_USER_ID 不存在于 Slack user fixture。")

    load_start = window_start - timedelta(days=settings.slack_raw_message_retention_days)
    messages = data_adapter.list_messages(
        load_start,
        window_end,
        tuple(channel.id for channel in channels),
    )
    discussion_analyzer = analyzer or RuleBasedSlackDiscussionAnalyzer()
    brief = discussion_analyzer.analyze(
        workspace,
        channels,
        users,
        messages,
        window_start=window_start,
        window_end=window_end,
        timezone=timezone,
        generated_at=local_now,
        target_date=target_date,
        current_user_id=settings.slack_current_user_id,
    )
    states = [
        SlackMessageCacheState(
            message_id=message.id,
            channel_id=message.channel_id,
            observed_at=local_now,
            expires_at=message.effective_at
            + timedelta(days=settings.slack_raw_message_retention_days),
        )
        for message in messages
    ]
    cursor_time = max((message.effective_at for message in messages), default=window_start)
    sync_state = SlackSyncState(
        workspace_id=workspace.id,
        cursor=f"fixture:{cursor_time.isoformat()}",
        last_read_at=local_now,
    )
    if repository is None and settings.database_path is not None:
        repository = SlackRepository(settings.database_path)
    if repository is not None:
        repository.save_brief(brief, states, sync_state)
    return brief


def _allowed_channels(
    channels: list[SlackChannel], configured: tuple[str, ...]
) -> list[SlackChannel]:
    if not configured:
        return channels
    allowed = set(configured)
    return [channel for channel in channels if channel.id in allowed or channel.name in allowed]


def _source_text(sources: tuple[SourceReference, ...]) -> str:
    rendered = []
    for source in sources:
        link = f" {source.url}" if source.url else ""
        rendered.append(f"{source.source_id}{link}")
    return "；".join(rendered)


def _participants_text(participants: tuple[str, ...]) -> str:
    return "、".join(participants) if participants else "未确认"


def _render_item(item: SlackBriefItem, timezone: ZoneInfo) -> str:
    return (
        f"- 【{KIND_LABELS[item.kind]}｜{CONFIDENCE_LABELS[item.confidence]}】"
        f"#{item.channel_name}｜{item.timestamp.astimezone(timezone):%Y-%m-%d %H:%M}｜"
        f"{item.text}｜参与人：{_participants_text(item.participant_user_ids)}｜"
        f"thread：{item.thread_id}｜来源：{_source_text(item.sources)}"
    )


def _render_discussion(item: SlackDiscussion, timezone: ZoneInfo) -> str:
    return (
        f"- 【{CONFIDENCE_LABELS[item.confidence]}】#{item.channel_name}｜"
        f"{item.started_at.astimezone(timezone):%Y-%m-%d %H:%M} 至 "
        f"{item.ended_at.astimezone(timezone):%Y-%m-%d %H:%M}｜{item.summary}｜"
        f"参与人：{_participants_text(item.participant_user_ids)}｜thread：{item.thread_id}｜"
        f"来源：{_source_text(item.sources)}"
    )


def _render_decision(item: SlackDecision, timezone: ZoneInfo) -> str:
    return (
        f"- 【明确决定｜{CONFIDENCE_LABELS[item.confidence]}】#{item.channel_name}｜"
        f"{item.decided_at.astimezone(timezone):%Y-%m-%d %H:%M}｜{item.text}｜"
        f"参与人：{_participants_text(item.participant_user_ids)}｜"
        f"来源：{_source_text(item.sources)}"
    )


def _render_task(item: CandidateTask, timezone: ZoneInfo) -> str:
    due = item.due_at.astimezone(timezone).strftime("%Y-%m-%d %H:%M") if item.due_at else "未提供"
    return (
        f"- 【候选待办】{item.text}｜负责人：{item.owner or '待确认'}｜截止：{due}｜"
        f"来源：{_source_text(item.sources)}"
    )


def _render_waiting(item: SlackWaitingItem, timezone: ZoneInfo) -> str:
    related = item.related_user_id or "未确认"
    return (
        f"- 【{WAITING_LABELS[item.kind]}｜{CONFIDENCE_LABELS[item.confidence]}】"
        f"#{item.channel_name}｜"
        f"{item.waiting_since.astimezone(timezone):%Y-%m-%d %H:%M}｜{item.text}｜"
        f"关联参与人：{related}｜thread：{item.thread_id}｜来源：{_source_text(item.sources)}"
    )


def render_slack_brief(brief: SlackBrief) -> str:
    timezone = ZoneInfo(brief.timezone)
    heading_date = brief.target_date.isoformat() if brief.target_date else "最近窗口"
    sections = [
        (
            "需要你关注",
            [_render_item(item, timezone) for item in brief.attention]
            or ["暂无需要你关注的 Slack 内容。"],
        ),
        (
            "最近讨论",
            [_render_discussion(item, timezone) for item in brief.discussions]
            or ["暂无最近讨论。"],
        ),
        (
            "明确决定",
            [_render_decision(item, timezone) for item in brief.decisions] or ["暂无明确决定。"],
        ),
        (
            "候选待办",
            [_render_task(item, timezone) for item in brief.candidate_tasks]
            or ["暂无 Slack 候选待办。"],
        ),
        (
            "等待他人",
            [_render_waiting(item, timezone) for item in brief.waiting_items] or ["暂无等待事项。"],
        ),
        (
            "未解决问题",
            [
                f"- 【候选】#{item.channel_name}｜{item.asked_at.astimezone(timezone):%Y-%m-%d %H:%M}｜"
                f"{item.text}｜提问人：{item.asker_user_id or '未确认'}｜"
                f"目标：{item.target_user_id or '未确认'}｜thread：{item.thread_id}｜"
                f"来源：{_source_text(item.sources)}"
                for item in brief.unresolved_questions
            ]
            or ["暂无未解决问题。"],
        ),
        (
            "信息不足",
            [_render_item(item, timezone) for item in brief.uncertainties] or ["暂无信息不足。"],
        ),
        ("被忽略的自动通知数量", [str(brief.ignored_bot_notifications)]),
    ]
    lines = [
        f"# AiSecretary Slack 讨论简报 - {heading_date}",
        "",
        (
            f"窗口：{brief.window_start.astimezone(timezone):%Y-%m-%d %H:%M} 至 "
            f"{brief.window_end.astimezone(timezone):%Y-%m-%d %H:%M}"
        ),
    ]
    for heading, body in sections:
        lines.extend(("", f"## {heading}", "", *body))
    return "\n".join(lines) + "\n"


def render_slack_discussions(brief: SlackBrief) -> str:
    timezone = ZoneInfo(brief.timezone)
    lines = ["# Slack 最近讨论", ""]
    lines.extend(
        [_render_discussion(item, timezone) for item in brief.discussions] or ["暂无最近讨论。"]
    )
    return "\n".join(lines) + "\n"


def render_slack_mentions(brief: SlackBrief) -> str:
    timezone = ZoneInfo(brief.timezone)
    lines = ["# Slack 明确 @提及", ""]
    if not brief.mentions:
        lines.append("暂无明确提及当前用户的消息。")
    for mention in brief.mentions:
        lines.append(
            f"- 【{CONFIDENCE_LABELS[mention.confidence]}】#{mention.channel_name}｜"
            f"{mention.mentioned_at.astimezone(timezone):%Y-%m-%d %H:%M}｜{mention.text}｜"
            f"发送人：{mention.author_user_id or '未确认'}｜thread：{mention.thread_id}｜"
            f"来源：{mention.source.source_id} {mention.source.url or ''}"
        )
    return "\n".join(lines) + "\n"


def render_slack_waiting(brief: SlackBrief) -> str:
    timezone = ZoneInfo(brief.timezone)
    lines = ["# Slack 等待事项", ""]
    lines.extend(
        [_render_waiting(item, timezone) for item in brief.waiting_items] or ["暂无等待事项。"]
    )
    return "\n".join(lines) + "\n"
