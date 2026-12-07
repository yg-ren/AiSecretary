from __future__ import annotations

from typing import Protocol

from pydantic import AwareDatetime, Field

from secretary.models import SecretaryModel
from secretary.slack.models import SlackMessage


class SlackDiscussionInput(SecretaryModel):
    workspace_id: str = Field(min_length=1)
    channel_id: str = Field(min_length=1)
    channel_name: str = Field(min_length=1)
    thread_id: str = Field(min_length=1)
    messages: tuple[SlackMessage, ...] = Field(min_length=1)
    is_dm: bool = False


class SlackAnalysisStatement(SecretaryModel):
    text: str = Field(min_length=1)
    source_message_ids: tuple[str, ...] = Field(min_length=1)


class SlackAnalysisTask(SlackAnalysisStatement):
    owner_user_id: str | None = None
    due_at: AwareDatetime | None = None


class SlackDiscussionAnalysis(SecretaryModel):
    summary: str = Field(min_length=1)
    confirmed_facts: tuple[SlackAnalysisStatement, ...] = ()
    proposed_ideas: tuple[SlackAnalysisStatement, ...] = ()
    confirmed_decisions: tuple[SlackAnalysisStatement, ...] = ()
    candidate_tasks: tuple[SlackAnalysisTask, ...] = ()
    task_owners: dict[str, str | None] = Field(default_factory=dict)
    deadlines: dict[str, AwareDatetime | None] = Field(default_factory=dict)
    waiting_for_user: tuple[SlackAnalysisStatement, ...] = ()
    waiting_for_others: tuple[SlackAnalysisStatement, ...] = ()
    unresolved_questions: tuple[SlackAnalysisStatement, ...] = ()
    uncertainty_notes: tuple[str, ...] = ()
    source_message_ids: tuple[str, ...] = ()
    validation_errors: tuple[str, ...] = ()


class SlackAnalysisProvider(Protocol):
    def analyze_discussion(self, discussion: SlackDiscussionInput) -> SlackDiscussionAnalysis: ...


class RuleBasedSlackAnalysisProvider:
    """Deterministic provider that only promotes explicit local analysis annotations."""

    def analyze_discussion(self, discussion: SlackDiscussionInput) -> SlackDiscussionAnalysis:
        facts: list[SlackAnalysisStatement] = []
        proposals: list[SlackAnalysisStatement] = []
        decisions: list[SlackAnalysisStatement] = []
        tasks: list[SlackAnalysisTask] = []
        questions: list[SlackAnalysisStatement] = []
        uncertainty: list[str] = []
        human_messages = [
            message for message in discussion.messages if not message.deleted and not message.bot_id
        ]
        for message in human_messages:
            source_ids = (message.id,)
            annotation = message.analysis
            if annotation.decision_text:
                decisions.append(
                    SlackAnalysisStatement(
                        text=annotation.decision_text, source_message_ids=source_ids
                    )
                )
            if annotation.proposal_text:
                proposals.append(
                    SlackAnalysisStatement(
                        text=annotation.proposal_text, source_message_ids=source_ids
                    )
                )
            if annotation.action_text:
                tasks.append(
                    SlackAnalysisTask(
                        text=annotation.action_text,
                        owner_user_id=annotation.action_owner_user_id,
                        due_at=annotation.action_due_at,
                        source_message_ids=source_ids,
                    )
                )
            if annotation.question_text:
                questions.append(
                    SlackAnalysisStatement(
                        text=annotation.question_text, source_message_ids=source_ids
                    )
                )
            if annotation.uncertainty_note:
                uncertainty.append(annotation.uncertainty_note)
            if message.text:
                facts.append(
                    SlackAnalysisStatement(
                        text="存在一条可追溯的来源消息。", source_message_ids=source_ids
                    )
                )
        summary = f"{len(human_messages)} 条有效消息；" + (
            human_messages[0].text[:120] if human_messages else "没有可分析的人类消息。"
        )
        return SlackDiscussionAnalysis(
            summary=summary,
            confirmed_facts=tuple(facts),
            proposed_ideas=tuple(proposals),
            confirmed_decisions=tuple(decisions),
            candidate_tasks=tuple(tasks),
            task_owners={task.text: task.owner_user_id for task in tasks},
            deadlines={task.text: task.due_at for task in tasks},
            unresolved_questions=tuple(questions),
            uncertainty_notes=tuple(uncertainty),
            source_message_ids=tuple(message.id for message in human_messages),
        )


class FakeSlackAnalysisProvider:
    def __init__(self, result: SlackDiscussionAnalysis) -> None:
        self.result = result
        self.calls: list[SlackDiscussionInput] = []

    def analyze_discussion(self, discussion: SlackDiscussionInput) -> SlackDiscussionAnalysis:
        self.calls.append(discussion)
        return self.result
