from datetime import date, datetime
from enum import StrEnum

from pydantic import AwareDatetime, Field, model_validator

from secretary.models import BriefItemKind, CandidateTask, SecretaryModel, SourceReference


class SlackChannelVisibility(StrEnum):
    PUBLIC = "public"
    PRIVATE = "private"
    DIRECT_MESSAGE = "direct_message"
    GROUP_DM = "group_dm"


class SlackConversationType(StrEnum):
    DIRECT_MESSAGE = "direct-message"
    GROUP_DM = "group-dm"


class SlackConfidence(StrEnum):
    CONFIRMED = "confirmed"
    CANDIDATE = "candidate"
    UNCERTAIN = "uncertain"


class SlackWaitingKind(StrEnum):
    FOR_CURRENT_USER = "for_current_user"
    CURRENT_USER_COMMITMENT = "current_user_commitment"
    FOR_OTHER_PERSON = "for_other_person"


class SlackWorkspace(SecretaryModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    domain: str = Field(min_length=1)


class SlackChannel(SecretaryModel):
    id: str = Field(min_length=1)
    workspace_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    visibility: SlackChannelVisibility
    topic: str | None = None
    is_archived: bool = False


class SlackConversationMetadata(SecretaryModel):
    safe_reference: str = Field(min_length=1)
    conversation_id: str = Field(min_length=1)
    conversation_type: SlackConversationType = SlackConversationType.GROUP_DM
    participant_display_names: tuple[str, ...] = ()
    latest_activity_at: AwareDatetime | None = None


class SlackUser(SecretaryModel):
    id: str = Field(min_length=1)
    workspace_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    email: str | None = None
    is_bot: bool = False


class SlackAttachmentMetadata(SecretaryModel):
    id: str = Field(min_length=1)
    file_name: str = Field(min_length=1)
    mime_type: str | None = None
    size_bytes: int | None = Field(default=None, ge=0)


class SlackMessageAnalysis(SecretaryModel):
    decision_text: str | None = None
    proposal_text: str | None = None
    question_text: str | None = None
    question_target_user_id: str | None = None
    action_text: str | None = None
    action_owner_user_id: str | None = None
    action_due_at: AwareDatetime | None = None
    action_completed: bool = False
    waiting_for_user_id: str | None = None
    uncertainty_note: str | None = None
    possible_duplicate_across_sources: bool = False


class SlackMessage(SecretaryModel):
    id: str = Field(min_length=1)
    channel_id: str = Field(min_length=1)
    channel_name: str | None = None
    workspace_id: str | None = None
    user_id: str | None = None
    author_display_name: str | None = None
    posted_at: AwareDatetime
    text: str = ""
    thread_root_id: str | None = None
    mentioned_user_ids: tuple[str, ...] = ()
    edited: bool = False
    edited_at: AwareDatetime | None = None
    deleted: bool = False
    bot_id: str | None = None
    permalink: str | None = None
    attachments: tuple[SlackAttachmentMetadata, ...] = ()
    reply_count: int = Field(default=0, ge=0)
    analysis: SlackMessageAnalysis = SlackMessageAnalysis()
    synthetic: bool = False

    @model_validator(mode="after")
    def deleted_message_contains_no_content_or_analysis(self) -> "SlackMessage":
        if self.deleted and (self.text or self.analysis != SlackMessageAnalysis()):
            raise ValueError("deleted Slack message must not contain content or analysis")
        if self.edited and self.edited_at is None:
            raise ValueError("edited Slack message requires edited_at")
        return self

    @property
    def effective_at(self) -> datetime:
        return self.edited_at if self.edited and self.edited_at else self.posted_at

    @property
    def safe_source_id(self) -> str:
        if self.workspace_id is None:
            return self.id
        return f"{self.workspace_id}:{self.channel_id}:{self.id}"

    @property
    def conversation_key(self) -> str:
        if self.workspace_id is None:
            return self.channel_id
        return f"{self.workspace_id}:{self.channel_id}"


class SlackThread(SecretaryModel):
    id: str = Field(min_length=1)
    channel_id: str = Field(min_length=1)
    root_message_id: str = Field(min_length=1)
    messages: tuple[SlackMessage, ...] = Field(min_length=1)
    started_at: AwareDatetime
    ended_at: AwareDatetime
    participant_user_ids: tuple[str, ...] = ()
    last_effective_update_at: AwareDatetime
    ignored_bot_message_ids: tuple[str, ...] = ()
    deleted_message_ids: tuple[str, ...] = ()
    sources: tuple[SourceReference, ...] = Field(min_length=1)


class SlackDiscussion(SecretaryModel):
    id: str = Field(min_length=1)
    workspace_id: str = Field(min_length=1)
    channel_id: str = Field(min_length=1)
    channel_name: str = Field(min_length=1)
    thread_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    started_at: AwareDatetime
    ended_at: AwareDatetime
    last_effective_update_at: AwareDatetime
    participant_user_ids: tuple[str, ...] = ()
    ignored_bot_message_ids: tuple[str, ...] = ()
    deleted_message_ids: tuple[str, ...] = ()
    sources: tuple[SourceReference, ...] = Field(min_length=1)
    confidence: SlackConfidence = SlackConfidence.CONFIRMED


class SlackDecision(SecretaryModel):
    id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    channel_id: str = Field(min_length=1)
    channel_name: str = Field(min_length=1)
    thread_id: str = Field(min_length=1)
    decided_at: AwareDatetime
    participant_user_ids: tuple[str, ...] = ()
    sources: tuple[SourceReference, ...] = Field(min_length=1)
    confidence: SlackConfidence = SlackConfidence.CONFIRMED


class SlackUnresolvedQuestion(SecretaryModel):
    id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    asker_user_id: str | None = None
    target_user_id: str | None = None
    channel_id: str = Field(min_length=1)
    channel_name: str = Field(min_length=1)
    thread_id: str = Field(min_length=1)
    asked_at: AwareDatetime
    sources: tuple[SourceReference, ...] = Field(min_length=1)
    confidence: SlackConfidence = SlackConfidence.CANDIDATE


class SlackMention(SecretaryModel):
    id: str = Field(min_length=1)
    message_id: str = Field(min_length=1)
    mentioned_user_id: str = Field(min_length=1)
    author_user_id: str | None = None
    channel_id: str = Field(min_length=1)
    channel_name: str = Field(min_length=1)
    thread_id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    mentioned_at: AwareDatetime
    source: SourceReference
    confidence: SlackConfidence = SlackConfidence.CONFIRMED


class SlackWaitingItem(SecretaryModel):
    id: str = Field(min_length=1)
    kind: SlackWaitingKind
    text: str = Field(min_length=1)
    channel_id: str = Field(min_length=1)
    channel_name: str = Field(min_length=1)
    thread_id: str = Field(min_length=1)
    waiting_since: AwareDatetime
    related_user_id: str | None = None
    sources: tuple[SourceReference, ...] = Field(min_length=1)
    confidence: SlackConfidence = SlackConfidence.CANDIDATE


class SlackBriefItem(SecretaryModel):
    kind: BriefItemKind
    text: str = Field(min_length=1)
    channel_id: str = Field(min_length=1)
    channel_name: str = Field(min_length=1)
    timestamp: AwareDatetime
    thread_id: str = Field(min_length=1)
    participant_user_ids: tuple[str, ...] = ()
    sources: tuple[SourceReference, ...] = Field(min_length=1)
    confidence: SlackConfidence


class SlackBrief(SecretaryModel):
    workspace_id: str = Field(min_length=1)
    target_date: date | None = None
    window_start: AwareDatetime
    window_end: AwareDatetime
    timezone: str
    generated_at: AwareDatetime
    attention: tuple[SlackBriefItem, ...] = ()
    discussions: tuple[SlackDiscussion, ...] = ()
    decisions: tuple[SlackDecision, ...] = ()
    candidate_tasks: tuple[CandidateTask, ...] = ()
    waiting_items: tuple[SlackWaitingItem, ...] = ()
    unresolved_questions: tuple[SlackUnresolvedQuestion, ...] = ()
    uncertainties: tuple[SlackBriefItem, ...] = ()
    mentions: tuple[SlackMention, ...] = ()
    ignored_bot_notifications: int = 0


class SlackMessageCacheState(SecretaryModel):
    message_id: str = Field(min_length=1)
    channel_id: str = Field(min_length=1)
    observed_at: AwareDatetime
    expires_at: AwareDatetime


class SlackSyncState(SecretaryModel):
    workspace_id: str = Field(min_length=1)
    cursor: str = Field(min_length=1)
    last_read_at: AwareDatetime
