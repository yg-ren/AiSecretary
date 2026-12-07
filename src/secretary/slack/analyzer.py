import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from secretary.analyzer import normalize_task_text
from secretary.models import BriefItemKind, CandidateTask, SourceReference, SourceType
from secretary.slack.models import (
    SlackBrief,
    SlackBriefItem,
    SlackChannel,
    SlackConfidence,
    SlackDecision,
    SlackDiscussion,
    SlackMention,
    SlackMessage,
    SlackThread,
    SlackUnresolvedQuestion,
    SlackUser,
    SlackWaitingItem,
    SlackWaitingKind,
    SlackWorkspace,
)


class SlackDiscussionAnalyzer(Protocol):
    def analyze(
        self,
        workspace: SlackWorkspace,
        channels: Sequence[SlackChannel],
        users: Sequence[SlackUser],
        messages: Sequence[SlackMessage],
        *,
        window_start: datetime,
        window_end: datetime,
        timezone: ZoneInfo,
        generated_at: datetime,
        target_date: date | None = None,
        current_user_id: str | None = None,
    ) -> SlackBrief: ...


@dataclass(frozen=True)
class _TaskInput:
    workspace_id: str
    text: str
    owner_user_id: str | None
    due_at: datetime | None
    channel_id: str
    channel_name: str
    thread_id: str
    source: SourceReference
    possible_duplicate_across_sources: bool


def _message_source(message: SlackMessage, channel_name: str) -> SourceReference:
    if message.deleted:
        label = f"#{channel_name} 已删除消息"
    elif message.bot_id:
        label = f"#{channel_name} 自动通知"
    else:
        label = f"#{channel_name} 消息"
    return SourceReference(
        source_type=SourceType.SLACK,
        source_id=message.safe_source_id,
        title=label,
        url=message.permalink,
        synthetic=message.synthetic,
    )


def _is_bot(message: SlackMessage, bot_user_ids: set[str]) -> bool:
    return message.bot_id is not None or message.user_id in bot_user_ids


class RuleBasedSlackDiscussionAnalyzer:
    def build_threads(
        self,
        messages: Sequence[SlackMessage],
        channels: Sequence[SlackChannel] = (),
        users: Sequence[SlackUser] = (),
    ) -> list[SlackThread]:
        channel_names = {channel.id: channel.name for channel in channels}
        bot_user_ids = {user.id for user in users if user.is_bot}
        grouped: dict[str, list[SlackMessage]] = {}
        for message in messages:
            root_id = message.thread_root_id or message.id
            grouped.setdefault(root_id, []).append(message)

        threads: list[SlackThread] = []
        for root_id, group in grouped.items():
            ordered = tuple(sorted(group, key=lambda item: (item.effective_at, item.id)))
            workspace_id = ordered[0].workspace_id
            thread_identity = f"{workspace_id}-{root_id}" if workspace_id else root_id
            channel_id = ordered[0].channel_id
            channel_name = channel_names.get(channel_id, channel_id)
            human_messages = [
                message
                for message in ordered
                if not message.deleted and not _is_bot(message, bot_user_ids)
            ]
            effective_messages = human_messages or list(ordered)
            participants = tuple(
                sorted({message.user_id for message in human_messages if message.user_id})
            )
            ignored_bots = tuple(
                message.id for message in ordered if _is_bot(message, bot_user_ids)
            )
            deleted = tuple(message.id for message in ordered if message.deleted)
            sources = tuple(_message_source(message, channel_name) for message in ordered)
            threads.append(
                SlackThread(
                    id=f"slack-thread-{thread_identity}",
                    channel_id=channel_id,
                    root_message_id=root_id,
                    messages=ordered,
                    started_at=min(message.posted_at for message in ordered),
                    ended_at=max(message.effective_at for message in ordered),
                    participant_user_ids=participants,
                    last_effective_update_at=max(
                        message.effective_at for message in effective_messages
                    ),
                    ignored_bot_message_ids=ignored_bots,
                    deleted_message_ids=deleted,
                    sources=sources,
                )
            )
        return sorted(threads, key=lambda thread: (thread.last_effective_update_at, thread.id))

    def analyze(
        self,
        workspace: SlackWorkspace,
        channels: Sequence[SlackChannel],
        users: Sequence[SlackUser],
        messages: Sequence[SlackMessage],
        *,
        window_start: datetime,
        window_end: datetime,
        timezone: ZoneInfo,
        generated_at: datetime,
        target_date: date | None = None,
        current_user_id: str | None = None,
    ) -> SlackBrief:
        channel_map = {channel.id: channel for channel in channels}
        user_map = {user.id: user for user in users}
        bot_user_ids = {user.id for user in users if user.is_bot}
        threads = self.build_threads(messages, channels, users)
        relevant_threads = [
            thread
            for thread in threads
            if window_start <= thread.last_effective_update_at < window_end
        ]

        discussions: list[SlackDiscussion] = []
        decisions: list[SlackDecision] = []
        attention: list[SlackBriefItem] = []
        unresolved: list[SlackUnresolvedQuestion] = []
        uncertainties: list[SlackBriefItem] = []
        mentions: list[SlackMention] = []
        waiting: list[SlackWaitingItem] = []
        task_inputs: list[_TaskInput] = []

        for thread in relevant_threads:
            channel = channel_map[thread.channel_id]
            human_messages = [
                message
                for message in thread.messages
                if not message.deleted and not _is_bot(message, bot_user_ids)
            ]
            if not human_messages:
                continue
            root = next(
                (message for message in human_messages if message.id == thread.root_message_id),
                human_messages[0],
            )
            summary_text = root.text.strip()
            if not summary_text:
                summary_text = "该讨论没有可确认的文本内容。"
            title = summary_text[:60]
            discussions.append(
                SlackDiscussion(
                    id=f"discussion-{workspace.id}-{thread.root_message_id}",
                    workspace_id=workspace.id,
                    channel_id=channel.id,
                    channel_name=channel.name,
                    thread_id=thread.id,
                    title=title,
                    summary=f"{len(human_messages)} 条有效消息；{summary_text}",
                    started_at=thread.started_at,
                    ended_at=thread.ended_at,
                    last_effective_update_at=thread.last_effective_update_at,
                    participant_user_ids=thread.participant_user_ids,
                    ignored_bot_message_ids=thread.ignored_bot_message_ids,
                    deleted_message_ids=thread.deleted_message_ids,
                    sources=thread.sources,
                )
            )

            for message in human_messages:
                source = _message_source(message, channel.name)
                analysis = message.analysis
                if analysis.decision_text:
                    decisions.append(
                        SlackDecision(
                            id=f"decision-{message.safe_source_id}",
                            text=analysis.decision_text,
                            channel_id=channel.id,
                            channel_name=channel.name,
                            thread_id=thread.id,
                            decided_at=message.effective_at,
                            participant_user_ids=thread.participant_user_ids,
                            sources=(source,),
                        )
                    )
                if analysis.proposal_text:
                    attention.append(
                        self._brief_item(
                            BriefItemKind.SUGGESTION,
                            f"提议（尚未决定）：{analysis.proposal_text}",
                            channel,
                            thread,
                            message,
                            source,
                            SlackConfidence.CANDIDATE,
                        )
                    )
                if analysis.action_text:
                    task_inputs.append(
                        _TaskInput(
                            workspace_id=workspace.id,
                            text=analysis.action_text,
                            owner_user_id=analysis.action_owner_user_id,
                            due_at=analysis.action_due_at,
                            channel_id=channel.id,
                            channel_name=channel.name,
                            thread_id=thread.id,
                            source=source,
                            possible_duplicate_across_sources=(
                                analysis.possible_duplicate_across_sources
                            ),
                        )
                    )
                    if (
                        current_user_id
                        and analysis.action_owner_user_id == current_user_id
                        and not analysis.action_completed
                    ):
                        waiting.append(
                            SlackWaitingItem(
                                id=f"waiting-commitment-{message.safe_source_id}",
                                kind=SlackWaitingKind.CURRENT_USER_COMMITMENT,
                                text=f"当前用户承诺：{analysis.action_text}",
                                channel_id=channel.id,
                                channel_name=channel.name,
                                thread_id=thread.id,
                                waiting_since=message.effective_at,
                                related_user_id=current_user_id,
                                sources=(source,),
                            )
                        )
                if analysis.waiting_for_user_id:
                    waiting.append(
                        SlackWaitingItem(
                            id=f"waiting-other-{message.safe_source_id}",
                            kind=SlackWaitingKind.FOR_OTHER_PERSON,
                            text="当前用户正在等待他人明确回复。",
                            channel_id=channel.id,
                            channel_name=channel.name,
                            thread_id=thread.id,
                            waiting_since=message.effective_at,
                            related_user_id=analysis.waiting_for_user_id,
                            sources=(source,),
                        )
                    )
                if analysis.question_text:
                    has_response = self._has_response(
                        thread,
                        message,
                        analysis.question_target_user_id,
                        bot_user_ids,
                    )
                    if not has_response:
                        question = SlackUnresolvedQuestion(
                            id=f"question-{message.safe_source_id}",
                            text=analysis.question_text,
                            asker_user_id=message.user_id,
                            target_user_id=analysis.question_target_user_id,
                            channel_id=channel.id,
                            channel_name=channel.name,
                            thread_id=thread.id,
                            asked_at=message.effective_at,
                            sources=(source,),
                        )
                        unresolved.append(question)
                        if current_user_id and analysis.question_target_user_id == current_user_id:
                            waiting.append(
                                SlackWaitingItem(
                                    id=f"waiting-current-{message.safe_source_id}",
                                    kind=SlackWaitingKind.FOR_CURRENT_USER,
                                    text=f"他人正在等待当前用户回答：{analysis.question_text}",
                                    channel_id=channel.id,
                                    channel_name=channel.name,
                                    thread_id=thread.id,
                                    waiting_since=message.effective_at,
                                    related_user_id=message.user_id,
                                    sources=(source,),
                                )
                            )
                        elif (
                            current_user_id
                            and message.user_id == current_user_id
                            and analysis.question_target_user_id
                        ):
                            waiting.append(
                                SlackWaitingItem(
                                    id=f"waiting-question-{message.safe_source_id}",
                                    kind=SlackWaitingKind.FOR_OTHER_PERSON,
                                    text=f"当前用户提问后仍无回复：{analysis.question_text}",
                                    channel_id=channel.id,
                                    channel_name=channel.name,
                                    thread_id=thread.id,
                                    waiting_since=message.effective_at,
                                    related_user_id=analysis.question_target_user_id,
                                    sources=(source,),
                                )
                            )
                if analysis.uncertainty_note:
                    uncertainties.append(
                        self._brief_item(
                            BriefItemKind.UNCERTAIN,
                            analysis.uncertainty_note,
                            channel,
                            thread,
                            message,
                            source,
                            SlackConfidence.UNCERTAIN,
                        )
                    )
                if current_user_id and current_user_id in message.mentioned_user_ids:
                    mention = SlackMention(
                        id=f"mention-{message.safe_source_id}-{current_user_id}",
                        message_id=message.id,
                        mentioned_user_id=current_user_id,
                        author_user_id=message.user_id,
                        channel_id=channel.id,
                        channel_name=channel.name,
                        thread_id=thread.id,
                        text=message.text,
                        mentioned_at=message.effective_at,
                        source=source,
                    )
                    mentions.append(mention)
                    attention.append(
                        self._brief_item(
                            BriefItemKind.FACT,
                            "当前用户被明确提及。",
                            channel,
                            thread,
                            message,
                            source,
                            SlackConfidence.CONFIRMED,
                        )
                    )

        tasks, task_uncertainties = self._build_tasks(task_inputs, user_map, generated_at)
        uncertainties.extend(task_uncertainties)
        if current_user_id is None:
            first_discussion = discussions[0] if discussions else None
            if first_discussion:
                uncertainties.append(
                    SlackBriefItem(
                        kind=BriefItemKind.UNCERTAIN,
                        text="未配置 SLACK_CURRENT_USER_ID，无法识别提及和部分等待事项。",
                        channel_id=first_discussion.channel_id,
                        channel_name=first_discussion.channel_name,
                        timestamp=generated_at,
                        thread_id=first_discussion.thread_id,
                        participant_user_ids=first_discussion.participant_user_ids,
                        sources=first_discussion.sources,
                        confidence=SlackConfidence.UNCERTAIN,
                    )
                )

        ignored_bot_count = sum(
            1
            for message in messages
            if window_start <= message.effective_at < window_end and _is_bot(message, bot_user_ids)
        )
        return SlackBrief(
            workspace_id=workspace.id,
            target_date=target_date,
            window_start=window_start,
            window_end=window_end,
            timezone=timezone.key,
            generated_at=generated_at,
            attention=tuple(sorted(attention, key=lambda item: (item.timestamp, item.thread_id))),
            discussions=tuple(discussions),
            decisions=tuple(decisions),
            candidate_tasks=tuple(tasks),
            waiting_items=tuple(self._dedupe_waiting(waiting)),
            unresolved_questions=tuple(unresolved),
            uncertainties=tuple(uncertainties),
            mentions=tuple(mentions),
            ignored_bot_notifications=ignored_bot_count,
        )

    @staticmethod
    def _brief_item(
        kind: BriefItemKind,
        text: str,
        channel: SlackChannel,
        thread: SlackThread,
        message: SlackMessage,
        source: SourceReference,
        confidence: SlackConfidence,
    ) -> SlackBriefItem:
        return SlackBriefItem(
            kind=kind,
            text=text,
            channel_id=channel.id,
            channel_name=channel.name,
            timestamp=message.effective_at,
            thread_id=thread.id,
            participant_user_ids=thread.participant_user_ids,
            sources=(source,),
            confidence=confidence,
        )

    @staticmethod
    def _has_response(
        thread: SlackThread,
        question: SlackMessage,
        target_user_id: str | None,
        bot_user_ids: set[str],
    ) -> bool:
        for message in thread.messages:
            if message.effective_at <= question.effective_at or message.deleted:
                continue
            if _is_bot(message, bot_user_ids):
                continue
            if target_user_id is None or message.user_id == target_user_id:
                return True
        return False

    @staticmethod
    def _dedupe_waiting(items: Sequence[SlackWaitingItem]) -> list[SlackWaitingItem]:
        grouped: dict[tuple[str, ...], SlackWaitingItem] = {}
        for item in items:
            key = (
                item.kind.value,
                normalize_task_text(item.text),
                item.channel_id,
                item.thread_id,
                item.related_user_id or "",
            )
            existing = grouped.get(key)
            if existing is None:
                grouped[key] = item
                continue
            sources = {source.source_id: source for source in (*existing.sources, *item.sources)}
            grouped[key] = existing.model_copy(
                update={
                    "waiting_since": min(existing.waiting_since, item.waiting_since),
                    "sources": tuple(sources[source_id] for source_id in sorted(sources)),
                }
            )
        return sorted(grouped.values(), key=lambda item: (item.waiting_since, item.id))

    @staticmethod
    def _build_tasks(
        task_inputs: Sequence[_TaskInput],
        user_map: dict[str, SlackUser],
        generated_at: datetime,
    ) -> tuple[list[CandidateTask], list[SlackBriefItem]]:
        grouped: dict[str, list[_TaskInput]] = {}
        for item in task_inputs:
            normalized = normalize_task_text(item.text)
            due_key = item.due_at.astimezone(UTC).isoformat() if item.due_at else ""
            group_key = "|".join(
                (
                    normalized,
                    item.workspace_id,
                    item.channel_id,
                    item.thread_id,
                    item.owner_user_id or "",
                    due_key,
                )
            )
            grouped.setdefault(group_key, []).append(item)

        tasks: list[CandidateTask] = []
        uncertainties: list[SlackBriefItem] = []
        for group_key, group in sorted(grouped.items()):
            first = group[0]
            normalized = normalize_task_text(first.text)
            sources = tuple(
                {source.source_id: source for source in (item.source for item in group)}[key]
                for key in sorted({item.source.source_id for item in group})
            )
            owner_ids = {item.owner_user_id for item in group if item.owner_user_id}
            owner_id = next(iter(owner_ids)) if len(owner_ids) == 1 else None
            owner = user_map[owner_id].display_name if owner_id in user_map else None
            due_values = {
                item.due_at.astimezone(UTC).isoformat(): item.due_at
                for item in group
                if item.due_at
            }
            due_at = next(iter(due_values.values())) if len(due_values) == 1 else None
            digest = hashlib.sha256(f"slack|{group_key}".encode()).hexdigest()
            task = CandidateTask(
                id=f"slack-candidate-{digest[:16]}",
                dedupe_key=digest,
                text=first.text,
                normalized_text=normalized,
                owner=owner,
                owner_needs_confirmation=owner is None,
                due_at=due_at,
                sources=sources,
                created_at=generated_at,
            )
            tasks.append(task)
            if owner is None:
                uncertainties.append(
                    SlackBriefItem(
                        kind=BriefItemKind.UNCERTAIN,
                        text=f"候选待办“{task.text}”缺少明确负责人。",
                        channel_id=first.channel_id,
                        channel_name=first.channel_name,
                        timestamp=generated_at,
                        thread_id=first.thread_id,
                        sources=sources,
                        confidence=SlackConfidence.UNCERTAIN,
                    )
                )
            if due_at is None:
                uncertainties.append(
                    SlackBriefItem(
                        kind=BriefItemKind.UNCERTAIN,
                        text=f"候选待办“{task.text}”缺少明确截止日期。",
                        channel_id=first.channel_id,
                        channel_name=first.channel_name,
                        timestamp=generated_at,
                        thread_id=first.thread_id,
                        sources=sources,
                        confidence=SlackConfidence.UNCERTAIN,
                    )
                )
            if any(item.possible_duplicate_across_sources for item in group):
                uncertainties.append(
                    SlackBriefItem(
                        kind=BriefItemKind.UNCERTAIN,
                        text=f"Possible duplicate across sources：候选待办“{task.text}”需人工确认。",
                        channel_id=first.channel_id,
                        channel_name=first.channel_name,
                        timestamp=generated_at,
                        thread_id=first.thread_id,
                        sources=sources,
                        confidence=SlackConfidence.UNCERTAIN,
                    )
                )
        return tasks, uncertainties
