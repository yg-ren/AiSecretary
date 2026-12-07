from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from secretary.adapters.base import SecretaryDataAdapter
from secretary.adapters.fixture import FixtureDataAdapter
from secretary.analyzer import RuleBasedSecretaryAnalyzer, SecretaryAnalyzer
from secretary.config import SecretarySettings
from secretary.models import BriefItem, BriefItemKind, CandidateTask, DailyBrief, SourceReference

Clock = Callable[[], datetime]


def _default_clock(timezone: ZoneInfo) -> datetime:
    return datetime.now(timezone)


def generate_daily_brief(
    settings: SecretarySettings,
    target_date: date | None = None,
    *,
    clock: Clock | None = None,
    adapter: SecretaryDataAdapter | None = None,
    analyzer: SecretaryAnalyzer | None = None,
) -> DailyBrief:
    timezone = settings.timezone_info
    now = (clock or (lambda: _default_clock(timezone)))()
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("clock must return a timezone-aware datetime")
    local_now = now.astimezone(timezone)
    brief_date = target_date or local_now.date()
    day_start = datetime.combine(brief_date, time.min, tzinfo=timezone)
    day_end = day_start + timedelta(days=1)

    owns_adapter = adapter is None
    data_adapter = adapter or FixtureDataAdapter(
        settings.fixture_emails_path, settings.fixture_calendar_path
    )
    daily_analyzer = analyzer or RuleBasedSecretaryAnalyzer()
    try:
        emails = data_adapter.list_recent_emails(day_start - timedelta(days=7), day_end)
        events = data_adapter.list_calendar_events(day_start, day_end)
        brief = daily_analyzer.analyze(emails, events, brief_date, timezone, local_now)
        return brief
    finally:
        if owns_adapter:
            close = getattr(data_adapter, "close", None)
            if close is not None:
                close()


KIND_LABELS = {
    BriefItemKind.FACT: "来源事实",
    BriefItemKind.ACTION: "提取行动",
    BriefItemKind.SUGGESTION: "程序建议",
    BriefItemKind.UNCERTAIN: "不确定",
}


def _source_text(source: SourceReference) -> str:
    source_names = {"email": "邮件", "calendar": "日历", "slack": "Slack"}
    source_name = source_names[source.source_type.value]
    return f"{source_name}《{source.title}》"


def _sources_text(sources: tuple[SourceReference, ...]) -> str:
    if not sources:
        return ""
    return "（来源：" + "；".join(_source_text(source) for source in sources) + "）"


def _render_items(items: tuple[BriefItem, ...], empty_text: str) -> list[str]:
    if not items:
        return [empty_text]
    return [
        f"- 【{KIND_LABELS[item.kind]}】{item.text}{_sources_text(item.sources)}" for item in items
    ]


def _render_tasks(tasks: tuple[CandidateTask, ...], timezone: ZoneInfo) -> list[str]:
    if not tasks:
        return ["暂无候选待办。"]
    rendered: list[str] = []
    for task in tasks:
        owner = task.owner or "待确认"
        due = (
            task.due_at.astimezone(timezone).strftime("%Y-%m-%d %H:%M") if task.due_at else "未提供"
        )
        rendered.append(
            f"- 【提取行动｜候选待办】{task.text}；负责人：{owner}；截止：{due}"
            f"{_sources_text(task.sources)}"
        )
    return rendered


def render_markdown(brief: DailyBrief) -> str:
    timezone = ZoneInfo(brief.timezone)
    sections: list[tuple[str, list[str]]] = [
        ("今日会议", _render_items(brief.meetings, "今日暂无会议。")),
        ("会前准备", _render_items(brief.preparations, "暂无可确认的会前准备。")),
        ("需要关注的邮件", _render_items(brief.attention_emails, "暂无需要关注的邮件。")),
        ("候选待办", _render_tasks(brief.candidate_tasks, timezone)),
        ("等待他人的事项", _render_items(brief.waiting_items, "暂无等待他人的事项。")),
        ("潜在风险", _render_items(brief.risks, "暂无已知潜在风险。")),
        (
            "信息不足或无法确认的内容",
            _render_items(brief.uncertainties, "暂无信息不足或无法确认的内容。"),
        ),
    ]
    lines = [
        f"# AiSecretary 日报 - {brief.target_date.isoformat()}",
        "",
        f"生成时间：{brief.generated_at.astimezone(timezone):%Y-%m-%d %H:%M %Z}",
    ]
    for heading, body in sections:
        lines.extend(("", f"## {heading}", "", *body))
    return "\n".join(lines) + "\n"
