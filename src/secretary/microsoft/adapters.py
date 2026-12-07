import logging
import re
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from secretary.errors import GraphInvalidResponseError
from secretary.models import (
    CalendarAttendee,
    CalendarEvent,
    CalendarRecurrence,
    EmailAddress,
    EmailMessage,
)

LOGGER = logging.getLogger(__name__)

MAIL_SELECT = (
    "id,conversationId,subject,sender,toRecipients,receivedDateTime,importance,isRead,"
    "bodyPreview,webLink"
)
CALENDAR_SELECT = (
    "id,iCalUId,changeKey,subject,start,end,isAllDay,location,organizer,attendees,"
    "responseStatus,onlineMeeting,onlineMeetingUrl,bodyPreview,recurrence,isCancelled,webLink"
)

WINDOWS_TIMEZONES = {
    "UTC": "UTC",
    "Eastern Standard Time": "America/New_York",
    "Central Standard Time": "America/Chicago",
    "Mountain Standard Time": "America/Denver",
    "Pacific Standard Time": "America/Los_Angeles",
}


class GraphJsonClient(Protocol):
    def get_json(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]: ...


def _require_aware(value: datetime, label: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{label} must be timezone-aware")


def _utc_rfc3339(value: datetime) -> str:
    _require_aware(value, "Graph range")
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _required_string(payload: Mapping[str, Any], field: str, record_type: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise GraphInvalidResponseError(f"Microsoft Graph {record_type} 记录缺少必需字段 {field}。")
    return value


def _parse_rfc3339(value: Any, field: str) -> datetime:
    if not isinstance(value, str):
        raise GraphInvalidResponseError(f"Microsoft Graph 字段 {field} 不是有效时间。")
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    normalized = re.sub(r"(\.\d{6})\d+(?=([+-]\d\d:\d\d)?$)", r"\1", normalized)
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise GraphInvalidResponseError(f"Microsoft Graph 字段 {field} 不是有效时间。") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise GraphInvalidResponseError(f"Microsoft Graph 字段 {field} 缺少时区。")
    return parsed


def _parse_graph_datetime(value: Any, field: str) -> datetime:
    if not isinstance(value, Mapping):
        raise GraphInvalidResponseError(f"Microsoft Graph 字段 {field} 结构无效。")
    raw_datetime = value.get("dateTime")
    if not isinstance(raw_datetime, str):
        raise GraphInvalidResponseError(f"Microsoft Graph 字段 {field}.dateTime 缺失。")
    normalized = raw_datetime[:-1] + "+00:00" if raw_datetime.endswith("Z") else raw_datetime
    normalized = re.sub(r"(\.\d{6})\d+(?=([+-]\d\d:\d\d)?$)", r"\1", normalized)
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise GraphInvalidResponseError(f"Microsoft Graph 字段 {field}.dateTime 无效。") from exc
    if parsed.tzinfo is not None and parsed.utcoffset() is not None:
        return parsed
    graph_zone = str(value.get("timeZone") or "")
    zone_name = WINDOWS_TIMEZONES.get(graph_zone, graph_zone)
    try:
        zone = ZoneInfo(zone_name)
    except ZoneInfoNotFoundError as exc:
        raise GraphInvalidResponseError(
            f"Microsoft Graph 字段 {field}.timeZone 无法识别。"
        ) from exc
    return parsed.replace(tzinfo=zone)


def _email_address(value: Any, field: str) -> EmailAddress:
    if not isinstance(value, Mapping):
        raise GraphInvalidResponseError(f"Microsoft Graph 字段 {field} 结构无效。")
    inner = value.get("emailAddress")
    if not isinstance(inner, Mapping):
        raise GraphInvalidResponseError(f"Microsoft Graph 字段 {field}.emailAddress 缺失。")
    address = _required_string(inner, "address", field)
    name = inner.get("name")
    return EmailAddress(name=str(name) if name else None, address=address)


def _optional_email_address(value: Any, field: str) -> EmailAddress | None:
    return None if value is None else _email_address(value, field)


def _paged_values(
    client: GraphJsonClient,
    initial_url: str,
    *,
    params: Mapping[str, str],
    headers: Mapping[str, str] | None,
    max_pages: int,
    max_items: int,
    record_type: str,
    require_complete: bool = False,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    next_url: str | None = initial_url
    next_params: Mapping[str, str] | None = params
    visited: set[str] = set()
    pages = 0
    initial_origin = urlsplit(initial_url)

    while next_url is not None:
        if next_url in visited:
            raise GraphInvalidResponseError(
                f"Microsoft Graph {record_type} 分页出现循环，读取已停止。"
            )
        if pages >= max_pages:
            if require_complete:
                raise GraphInvalidResponseError("Graph mail collection exceeded its page budget.")
            LOGGER.warning("Graph %s paging stopped at max_pages=%d", record_type, max_pages)
            break
        visited.add(next_url)
        payload = client.get_json(next_url, params=next_params, headers=headers)
        pages += 1
        values = payload.get("value")
        if not isinstance(values, list):
            raise GraphInvalidResponseError(f"Microsoft Graph {record_type} 响应缺少 value 列表。")
        for value in values:
            if not isinstance(value, dict):
                raise GraphInvalidResponseError(f"Microsoft Graph {record_type} value 项结构无效。")
            if len(results) >= max_items:
                if require_complete:
                    raise GraphInvalidResponseError(
                        "Graph mail collection exceeded its item budget."
                    )
                LOGGER.warning("Graph %s reading stopped at max_items=%d", record_type, max_items)
                return results
            results.append(value)

        next_link = payload.get("@odata.nextLink")
        if next_link is None:
            next_url = None
        elif not isinstance(next_link, str):
            raise GraphInvalidResponseError(f"Microsoft Graph {record_type} nextLink 无效。")
        else:
            next_origin = urlsplit(next_link)
            if (
                next_origin.scheme != "https"
                or next_origin.netloc.casefold() != initial_origin.netloc.casefold()
            ):
                raise GraphInvalidResponseError(
                    f"Microsoft Graph {record_type} nextLink 来源无效。"
                )
            next_url = next_link
            next_params = None
    return results


def _mail_from_graph(payload: Mapping[str, Any]) -> EmailMessage:
    recipients = payload.get("toRecipients") or []
    if not isinstance(recipients, list):
        raise GraphInvalidResponseError("Microsoft Graph 邮件字段 toRecipients 结构无效。")
    return EmailMessage(
        id=_required_string(payload, "id", "邮件"),
        conversation_id=payload.get("conversationId"),
        subject=_required_string(payload, "subject", "邮件"),
        sender=_email_address(payload.get("sender"), "sender"),
        recipients=tuple(_email_address(recipient, "toRecipients") for recipient in recipients),
        received_at=_parse_rfc3339(payload.get("receivedDateTime"), "receivedDateTime"),
        importance=str(payload["importance"]) if payload.get("importance") else None,
        is_read=payload.get("isRead") if isinstance(payload.get("isRead"), bool) else None,
        body_preview=str(payload.get("bodyPreview") or ""),
        web_url=str(payload["webLink"]) if payload.get("webLink") else None,
    )


def _recurrence_from_graph(value: Any) -> CalendarRecurrence | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise GraphInvalidResponseError("Microsoft Graph 日历字段 recurrence 结构无效。")
    pattern = value.get("pattern") or {}
    recurrence_range = value.get("range") or {}
    if not isinstance(pattern, Mapping) or not isinstance(recurrence_range, Mapping):
        raise GraphInvalidResponseError("Microsoft Graph 日历 recurrence 子字段结构无效。")

    def parsed_date(field: str) -> date | None:
        raw = recurrence_range.get(field)
        if raw is None:
            return None
        try:
            return date.fromisoformat(str(raw))
        except ValueError as exc:
            raise GraphInvalidResponseError(
                f"Microsoft Graph 日历 recurrence.{field} 无效。"
            ) from exc

    days = pattern.get("daysOfWeek") or []
    if not isinstance(days, list):
        raise GraphInvalidResponseError("Microsoft Graph 日历 recurrence.daysOfWeek 结构无效。")
    return CalendarRecurrence(
        pattern_type=str(pattern["type"]) if pattern.get("type") else None,
        interval=pattern.get("interval") if isinstance(pattern.get("interval"), int) else None,
        days_of_week=tuple(str(day) for day in days),
        range_type=str(recurrence_range["type"]) if recurrence_range.get("type") else None,
        start_date=parsed_date("startDate"),
        end_date=parsed_date("endDate"),
        number_of_occurrences=(
            recurrence_range.get("numberOfOccurrences")
            if isinstance(recurrence_range.get("numberOfOccurrences"), int)
            else None
        ),
    )


def _calendar_from_graph(payload: Mapping[str, Any]) -> CalendarEvent:
    raw_attendees = payload.get("attendees") or []
    if not isinstance(raw_attendees, list):
        raise GraphInvalidResponseError("Microsoft Graph 日历字段 attendees 结构无效。")
    attendees: list[CalendarAttendee] = []
    for attendee in raw_attendees:
        if not isinstance(attendee, Mapping):
            raise GraphInvalidResponseError("Microsoft Graph 日历 attendee 结构无效。")
        status = attendee.get("status") or {}
        response = status.get("response") if isinstance(status, Mapping) else None
        attendees.append(
            CalendarAttendee(
                email=_email_address(attendee, "attendees"),
                response_status=str(response) if response else None,
            )
        )
    location = payload.get("location") or {}
    if not isinstance(location, Mapping):
        raise GraphInvalidResponseError("Microsoft Graph 日历字段 location 结构无效。")
    response_status = payload.get("responseStatus") or {}
    online_meeting = payload.get("onlineMeeting") or {}
    if not isinstance(response_status, Mapping) or not isinstance(online_meeting, Mapping):
        raise GraphInvalidResponseError("Microsoft Graph 日历响应或在线会议信息结构无效。")
    return CalendarEvent(
        id=_required_string(payload, "id", "日历"),
        ical_uid=str(payload["iCalUId"]) if payload.get("iCalUId") else None,
        change_key=str(payload["changeKey"]) if payload.get("changeKey") else None,
        subject=_required_string(payload, "subject", "日历"),
        start=_parse_graph_datetime(payload.get("start"), "start"),
        end=_parse_graph_datetime(payload.get("end"), "end"),
        is_all_day=bool(payload.get("isAllDay", False)),
        attendees=tuple(attendees),
        organizer=_optional_email_address(payload.get("organizer"), "organizer"),
        response_status=(
            str(response_status["response"]) if response_status.get("response") else None
        ),
        description=str(payload["bodyPreview"]) if payload.get("bodyPreview") else None,
        location=str(location["displayName"]) if location.get("displayName") else None,
        online_meeting_url=(
            str(online_meeting["joinUrl"])
            if online_meeting.get("joinUrl")
            else (str(payload["onlineMeetingUrl"]) if payload.get("onlineMeetingUrl") else None)
        ),
        recurrence=_recurrence_from_graph(payload.get("recurrence")),
        is_cancelled=bool(payload.get("isCancelled", False)),
        web_url=str(payload["webLink"]) if payload.get("webLink") else None,
    )


class MicrosoftMailAdapter:
    def __init__(
        self,
        client: GraphJsonClient,
        graph_base_url: str,
        *,
        max_pages: int = 5,
        max_messages: int = 100,
        max_window_days: int = 30,
    ) -> None:
        self._client = client
        self._base_url = graph_base_url.rstrip("/")
        self._max_pages = max_pages
        self._max_messages = max_messages
        self._max_window_days = max_window_days

    def list_recent_emails(self, start: datetime, end: datetime) -> list[EmailMessage]:
        _require_aware(start, "email range start")
        _require_aware(end, "email range end")
        if end <= start:
            raise ValueError("email range end must be after start")
        earliest_allowed = end - timedelta(days=self._max_window_days)
        effective_start = max(start, earliest_allowed)
        if effective_start != start:
            LOGGER.warning("Graph mail range limited to max_window_days=%d", self._max_window_days)
        records = _paged_values(
            self._client,
            f"{self._base_url}/me/mailFolders/inbox/messages",
            params={
                "$select": MAIL_SELECT,
                "$orderby": "receivedDateTime desc",
                "$filter": f"receivedDateTime ge {_utc_rfc3339(effective_start)}",
                "$top": str(min(50, self._max_messages)),
            },
            headers=None,
            max_pages=self._max_pages,
            max_items=self._max_messages,
            record_type="mail",
        )
        emails = [_mail_from_graph(record) for record in records]
        return sorted(
            (email for email in emails if effective_start <= email.received_at < end),
            key=lambda email: (email.received_at, email.id),
            reverse=True,
        )

    def list_intake_emails(self, start: datetime, end: datetime) -> list[EmailMessage]:
        _require_aware(start, "email range start")
        _require_aware(end, "email range end")
        if end <= start:
            raise ValueError("email range end must be after start")
        records = _paged_values(
            self._client,
            f"{self._base_url}/me/mailFolders/inbox/messages",
            params={
                "$select": MAIL_SELECT + ",body",
                "$orderby": "receivedDateTime desc",
                "$filter": f"receivedDateTime ge {_utc_rfc3339(start)} and "
                f"receivedDateTime lt {_utc_rfc3339(end)}",
                "$top": "50",
            },
            headers={"Prefer": 'outlook.body-content-type="text"'},
            max_pages=1000,
            max_items=50000,
            record_type="mail",
            require_complete=True,
        )
        messages = []
        for record in records:
            body = record.get("body")
            if (
                not isinstance(body, dict)
                or str(body.get("contentType", "")).casefold() != "text"
                or not isinstance(body.get("content"), str)
            ):
                raise GraphInvalidResponseError("Graph did not return the complete text body.")
            message = _mail_from_graph(record).model_copy(update={"body_preview": body["content"]})
            if start <= message.received_at < end:
                messages.append(message)
        return sorted(messages, key=lambda item: (item.received_at, item.id))


class MicrosoftCalendarAdapter:
    def __init__(
        self,
        client: GraphJsonClient,
        graph_base_url: str,
        *,
        max_pages: int = 5,
        max_events: int = 200,
    ) -> None:
        self._client = client
        self._base_url = graph_base_url.rstrip("/")
        self._max_pages = max_pages
        self._max_events = max_events

    def list_calendar_events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
        _require_aware(start, "calendar range start")
        _require_aware(end, "calendar range end")
        if end <= start:
            raise ValueError("calendar range end must be after start")
        records = _paged_values(
            self._client,
            f"{self._base_url}/me/calendarView",
            params={
                "startDateTime": _utc_rfc3339(start),
                "endDateTime": _utc_rfc3339(end),
                "$select": CALENDAR_SELECT,
                "$orderby": "start/dateTime",
                "$top": str(min(50, self._max_events)),
            },
            headers={"Prefer": 'outlook.timezone="UTC"'},
            max_pages=self._max_pages,
            max_items=self._max_events,
            record_type="calendar",
        )
        events = [_calendar_from_graph(record) for record in records]
        return sorted(events, key=lambda event: (event.start, event.id))
