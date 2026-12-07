import hashlib
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from secretary.models import (
    BriefItem,
    BriefItemKind,
    CalendarEvent,
    CandidateTask,
    DailyBrief,
    EmailMessage,
    SourceReference,
    SourceType,
)


class SecretaryAnalyzer(Protocol):
    def analyze(
        self,
        emails: Sequence[EmailMessage],
        calendar_events: Sequence[CalendarEvent],
        target_date: date,
        timezone: ZoneInfo,
        generated_at: datetime,
    ) -> DailyBrief: ...


@dataclass(frozen=True)
class _TaskInput:
    text: str
    owner: str | None
    due_at: datetime | None
    source: SourceReference


def normalize_task_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[^\w]+", "", normalized, flags=re.UNICODE)


def _email_source(email: EmailMessage) -> SourceReference:
    return SourceReference(
        source_type=SourceType.EMAIL,
        source_id=email.id,
        title=email.subject,
        url=email.web_url,
        synthetic=email.synthetic,
    )


def _calendar_source(event: CalendarEvent) -> SourceReference:
    return SourceReference(
        source_type=SourceType.CALENDAR,
        source_id=event.id,
        title=event.subject,
        url=event.web_url,
        synthetic=event.synthetic,
    )


class RuleBasedSecretaryAnalyzer:
    def analyze(
        self,
        emails: Sequence[EmailMessage],
        calendar_events: Sequence[CalendarEvent],
        target_date: date,
        timezone: ZoneInfo,
        generated_at: datetime,
    ) -> DailyBrief:
        meetings: list[BriefItem] = []
        preparations: list[BriefItem] = []
        attention_emails: list[BriefItem] = []
        waiting_items: list[BriefItem] = []
        risks: list[BriefItem] = []
        uncertainties: list[BriefItem] = []
        task_inputs: list[_TaskInput] = []

        todays_events = [
            event
            for event in calendar_events
            if not event.is_cancelled and event.start.astimezone(timezone).date() == target_date
        ]
        for event in todays_events:
            source = _calendar_source(event)
            local_start = event.start.astimezone(timezone)
            local_end = event.end.astimezone(timezone)
            schedule = "全天" if event.is_all_day else f"{local_start:%H:%M}-{local_end:%H:%M}"
            details = f"{schedule} 《{event.subject}》"
            if event.location:
                details += f"，地点：{event.location}"
            if event.attendees:
                details += f"，参与者：{len(event.attendees)} 人"
            meetings.append(BriefItem(kind=BriefItemKind.FACT, text=details, sources=(source,)))

            if event.description:
                preparations.append(
                    BriefItem(
                        kind=BriefItemKind.SUGGESTION,
                        text=f"建议会前查看《{event.subject}》中已有的会议描述。",
                        sources=(source,),
                    )
                )
            elif event.attendees:
                preparations.append(
                    BriefItem(
                        kind=BriefItemKind.SUGGESTION,
                        text=f"建议会前确认《{event.subject}》与参与者的沟通重点。",
                        sources=(source,),
                    )
                )
            else:
                uncertainties.append(
                    BriefItem(
                        kind=BriefItemKind.UNCERTAIN,
                        text=f"会议《{event.subject}》没有描述，无法确认会前准备内容。",
                        sources=(source,),
                    )
                )

            if event.action_text:
                task_inputs.append(
                    _TaskInput(
                        text=event.action_text,
                        owner=event.action_owner,
                        due_at=event.action_due_at,
                        source=source,
                    )
                )

        for email in emails:
            source = _email_source(email)
            reasons: list[str] = []
            if email.requires_reply:
                reasons.append("需要回复")
            if email.importance == "high":
                reasons.append("高重要性")
            if email.is_read is False:
                reasons.append("尚未阅读")
            if email.action_due_at:
                local_due = email.action_due_at.astimezone(timezone)
                reasons.append(f"含明确截止时间 {local_due:%Y-%m-%d %H:%M}")
            if email.action_text and not reasons:
                reasons.append("包含候选行动")
            if email.waiting_for:
                reasons.append("正在等待外部反馈")
            if reasons:
                attention_emails.append(
                    BriefItem(
                        kind=BriefItemKind.FACT,
                        text=f"邮件《{email.subject}》：{'；'.join(reasons)}。",
                        sources=(source,),
                    )
                )

            if email.action_text:
                task_inputs.append(
                    _TaskInput(
                        text=email.action_text,
                        owner=email.action_owner,
                        due_at=email.action_due_at,
                        source=source,
                    )
                )
            if email.waiting_for:
                waiting_items.append(
                    BriefItem(
                        kind=BriefItemKind.FACT,
                        text=email.waiting_for,
                        sources=(source,),
                    )
                )
            if email.risk_note:
                risks.append(
                    BriefItem(
                        kind=BriefItemKind.FACT,
                        text=email.risk_note,
                        sources=(source,),
                    )
                )

        candidate_tasks, task_uncertainties = self._build_tasks(task_inputs, generated_at)
        uncertainties.extend(task_uncertainties)

        return DailyBrief(
            target_date=target_date,
            timezone=timezone.key,
            generated_at=generated_at,
            meetings=tuple(meetings),
            preparations=tuple(preparations),
            attention_emails=tuple(attention_emails),
            candidate_tasks=tuple(candidate_tasks),
            waiting_items=tuple(waiting_items),
            risks=tuple(risks),
            uncertainties=tuple(uncertainties),
        )

    @staticmethod
    def _build_tasks(
        task_inputs: Sequence[_TaskInput], generated_at: datetime
    ) -> tuple[list[CandidateTask], list[BriefItem]]:
        grouped: dict[str, list[_TaskInput]] = {}
        for item in task_inputs:
            normalized = normalize_task_text(item.text)
            if not normalized:
                continue
            grouped.setdefault(normalized, []).append(item)

        tasks: list[CandidateTask] = []
        uncertainties: list[BriefItem] = []
        for normalized, group in sorted(grouped.items()):
            source_map = {
                (item.source.source_type.value, item.source.source_id): item.source
                for item in group
            }
            sources = tuple(source_map[key] for key in sorted(source_map))
            owners = {item.owner for item in group if item.owner}
            owner = next(iter(owners)) if len(owners) == 1 else None

            due_values = {
                item.due_at.astimezone(UTC).isoformat(): item.due_at
                for item in group
                if item.due_at is not None
            }
            due_at = next(iter(due_values.values())) if len(due_values) == 1 else None
            digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
            task = CandidateTask(
                id=f"candidate-{digest[:16]}",
                dedupe_key=digest,
                text=group[0].text,
                normalized_text=normalized,
                owner=owner,
                owner_needs_confirmation=owner is None,
                due_at=due_at,
                sources=sources,
                created_at=generated_at,
            )
            tasks.append(task)

            if owner is None:
                reason = "来源未提供明确负责人" if not owners else "来源中的负责人不一致"
                uncertainties.append(
                    BriefItem(
                        kind=BriefItemKind.UNCERTAIN,
                        text=f"候选待办“{task.text}”{reason}，需确认负责人。",
                        sources=sources,
                    )
                )
            if due_at is None:
                reason = "来源未提供截止日期" if not due_values else "来源中的截止日期不一致"
                uncertainties.append(
                    BriefItem(
                        kind=BriefItemKind.UNCERTAIN,
                        text=f"候选待办“{task.text}”{reason}，未设置截止日期。",
                        sources=sources,
                    )
                )

        return tasks, uncertainties
