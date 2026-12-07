import hashlib
import json
from datetime import date
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, NaiveDatetime, model_validator


class SecretaryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EmailAddress(SecretaryModel):
    name: str | None = None
    address: str | None = Field(default=None, min_length=3)


class CalendarAttendee(SecretaryModel):
    email: EmailAddress
    response_status: str | None = None


class CalendarRecurrence(SecretaryModel):
    pattern_type: str | None = None
    interval: int | None = None
    days_of_week: tuple[str, ...] = ()
    range_type: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    number_of_occurrences: int | None = None


class SourceType(StrEnum):
    EMAIL = "email"
    CALENDAR = "calendar"
    SLACK = "slack"
    X = "x"
    RECIPE = "recipe"
    USER_STATEMENT = "user_statement"
    CONVERSATION = "conversation"


class SourceReference(SecretaryModel):
    source_type: SourceType
    source_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    url: str | None = None
    synthetic: bool = False


def sources_are_exclusively_slack(sources: tuple[SourceReference, ...]) -> bool:
    return bool(sources) and all(source.source_type == SourceType.SLACK for source in sources)


class EmailMessage(SecretaryModel):
    id: str = Field(min_length=1)
    conversation_id: str | None = None
    subject: str = Field(min_length=1)
    sender: EmailAddress
    recipients: tuple[EmailAddress, ...] = ()
    received_at: AwareDatetime
    importance: str | None = None
    is_read: bool | None = None
    body_preview: str = ""
    requires_reply: bool = False
    action_text: str | None = None
    action_owner: str | None = None
    action_due_at: AwareDatetime | None = None
    waiting_for: str | None = None
    risk_note: str | None = None
    web_url: str | None = None
    synthetic: bool = False

    def content_fingerprint(self) -> str:
        payload = json.dumps(
            self.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class CalendarEvent(SecretaryModel):
    id: str = Field(min_length=1)
    ical_uid: str | None = None
    change_key: str | None = None
    subject: str = Field(min_length=1)
    start: AwareDatetime
    end: AwareDatetime
    display_start: NaiveDatetime | None = None
    display_end: NaiveDatetime | None = None
    is_all_day: bool = False
    attendees: tuple[CalendarAttendee, ...] = ()
    organizer: EmailAddress | None = None
    response_status: str | None = None
    description: str | None = None
    location: str | None = None
    online_meeting_url: str | None = None
    recurrence: CalendarRecurrence | None = None
    recurrence_state: str | None = None
    busy_status: str | None = None
    last_modified_at: AwareDatetime | None = None
    calendar_id: str | None = None
    is_owner_calendar: bool | None = None
    is_cancelled: bool = False
    action_text: str | None = None
    action_owner: str | None = None
    action_due_at: AwareDatetime | None = None
    web_url: str | None = None
    synthetic: bool = False

    @model_validator(mode="after")
    def end_must_follow_start(self) -> "CalendarEvent":
        if self.end <= self.start:
            raise ValueError("calendar event end must be after start")
        return self


class TaskStatus(StrEnum):
    CANDIDATE = "candidate"
    CONFIRMED = "confirmed"
    COMPLETED = "completed"
    DISMISSED = "dismissed"


class CandidateTask(SecretaryModel):
    id: str = Field(min_length=1)
    dedupe_key: str = Field(min_length=1)
    text: str = Field(min_length=1)
    normalized_text: str = Field(min_length=1)
    owner: str | None = None
    owner_needs_confirmation: bool = False
    due_at: AwareDatetime | None = None
    sources: tuple[SourceReference, ...] = Field(min_length=1)
    created_at: AwareDatetime
    status: TaskStatus = TaskStatus.CANDIDATE


class BriefItemKind(StrEnum):
    FACT = "fact"
    ACTION = "action"
    SUGGESTION = "suggestion"
    UNCERTAIN = "uncertain"


class BriefItem(SecretaryModel):
    kind: BriefItemKind
    text: str = Field(min_length=1)
    sources: tuple[SourceReference, ...] = ()


class DailyBrief(SecretaryModel):
    target_date: date
    timezone: str
    generated_at: AwareDatetime
    meetings: tuple[BriefItem, ...] = ()
    preparations: tuple[BriefItem, ...] = ()
    attention_emails: tuple[BriefItem, ...] = ()
    candidate_tasks: tuple[CandidateTask, ...] = ()
    waiting_items: tuple[BriefItem, ...] = ()
    risks: tuple[BriefItem, ...] = ()
    uncertainties: tuple[BriefItem, ...] = ()
