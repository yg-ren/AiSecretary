from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit

import requests
from pydantic import ValidationError

from secretary.config import SecretarySettings
from secretary.errors import CloudDataPermissionError, DeepSeekError
from secretary.slack.providers import (
    SlackAnalysisStatement,
    SlackDiscussionAnalysis,
    SlackDiscussionInput,
)

EMAIL_PATTERN = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
URL_PATTERN = re.compile(r"https?://[^\s<>]+")


class CloudPreview:
    def __init__(
        self,
        *,
        channels: int,
        threads: int,
        messages: int,
        characters: int,
        redactions: int,
        possibly_sensitive: bool,
        truncated: bool,
    ) -> None:
        self.channels = channels
        self.threads = threads
        self.messages = messages
        self.characters = characters
        self.redactions = redactions
        self.possibly_sensitive = possibly_sensitive
        self.truncated = truncated


@dataclass(frozen=True)
class PreparedCloudDiscussion:
    payload: dict[str, object]
    preview: CloudPreview
    source_message_ids: frozenset[str]


@dataclass(frozen=True)
class DeepSeekHttpResponse:
    status_code: int
    payload: object


class DeepSeekTransport(Protocol):
    def post(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        json_payload: Mapping[str, object],
        timeout: float,
    ) -> DeepSeekHttpResponse: ...


class RequestsDeepSeekTransport:
    def post(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        json_payload: Mapping[str, object],
        timeout: float,
    ) -> DeepSeekHttpResponse:
        try:
            response = requests.post(
                url,
                headers=dict(headers),
                json=dict(json_payload),
                timeout=timeout,
            )
        except requests.Timeout as exc:
            raise DeepSeekError("DeepSeek 请求超时。") from exc
        except requests.RequestException as exc:
            raise DeepSeekError("DeepSeek 请求失败。") from exc
        try:
            payload = response.json()
        except ValueError as exc:
            raise DeepSeekError("DeepSeek 返回非法 JSON。") from exc
        return DeepSeekHttpResponse(status_code=response.status_code, payload=payload)


class FakeDeepSeekTransport:
    def __init__(self, response: DeepSeekHttpResponse | Exception) -> None:
        self.response = response
        self.calls: list[tuple[str, Mapping[str, str], Mapping[str, object]]] = []

    def post(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        json_payload: Mapping[str, object],
        timeout: float,
    ) -> DeepSeekHttpResponse:
        self.calls.append((url, dict(headers), dict(json_payload)))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def prepare_cloud_discussion(
    settings: SecretarySettings, discussion: SlackDiscussionInput
) -> PreparedCloudDiscussion:
    allowed = set(settings.slack_allowed_channels)
    if discussion.channel_id not in allowed and discussion.channel_name not in allowed:
        raise CloudDataPermissionError("频道不在 SLACK_ALLOWED_CHANNELS 白名单，拒绝云端发送。")
    if discussion.is_dm:
        raise CloudDataPermissionError("DM 数据不得发送到云模型。")

    people: dict[str, str] = {}
    rendered_messages: list[dict[str, str]] = []
    redactions = 0
    characters = 0
    truncated = False
    possibly_sensitive = False
    source_ids: set[str] = set()
    seen: set[str] = set()
    for message in discussion.messages:
        if message.id in seen or message.deleted or message.bot_id or not message.text.strip():
            continue
        seen.add(message.id)
        text = message.text.strip()
        if EMAIL_PATTERN.search(text):
            possibly_sensitive = True
        if settings.slack_redact_email_addresses:
            text, count = EMAIL_PATTERN.subn("[redacted-email]", text)
            redactions += count
        text = URL_PATTERN.sub(_strip_url_query, text)
        remaining = settings.deepseek_max_input_characters - characters
        if remaining <= 0:
            truncated = True
            break
        if len(text) > remaining:
            text = text[:remaining]
            truncated = True
        author = message.user_id or "unknown"
        if author not in people:
            people[author] = f"person-{len(people) + 1}"
        rendered_messages.append(
            {
                "source_message_id": message.id,
                "author": people[author],
                "posted_at": message.posted_at.isoformat(),
                "text": text,
            }
        )
        characters += len(text)
        source_ids.add(message.id)

    payload = {
        "workspace": "workspace-1",
        "channel": "allowed-channel-1",
        "thread_id": discussion.thread_id,
        "messages": rendered_messages,
    }
    return PreparedCloudDiscussion(
        payload=payload,
        preview=CloudPreview(
            channels=1,
            threads=1,
            messages=len(rendered_messages),
            characters=characters,
            redactions=redactions,
            possibly_sensitive=possibly_sensitive,
            truncated=truncated,
        ),
        source_message_ids=frozenset(source_ids),
    )


def _strip_url_query(match: re.Match[str]) -> str:
    url = match.group(0)
    parsed = urlsplit(url)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


class DeepSeekSlackAnalysisProvider:
    def __init__(
        self,
        settings: SecretarySettings,
        *,
        transport: DeepSeekTransport | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport or RequestsDeepSeekTransport()

    def analyze_discussion(self, discussion: SlackDiscussionInput) -> SlackDiscussionAnalysis:
        if self._settings.slack_analyzer != "deepseek":
            raise CloudDataPermissionError("未明确选择 deepseek analyzer。")
        if not self._settings.deepseek_api_key:
            raise CloudDataPermissionError("缺少 DEEPSEEK_API_KEY。")
        if not self._settings.ai_allow_cloud_slack_data:
            raise CloudDataPermissionError("AI_ALLOW_CLOUD_SLACK_DATA 未显式设置为 true。")
        if not self._settings.deepseek_model:
            raise CloudDataPermissionError("缺少 DEEPSEEK_MODEL。")
        prepared = prepare_cloud_discussion(self._settings, discussion)
        if not prepared.preview.messages:
            raise DeepSeekError("没有符合出站策略的 Slack 消息。")

        request_payload = {
            "model": self._settings.deepseek_model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Return one JSON object matching the requested Slack analysis schema. "
                        "Distinguish facts, proposals, decisions, tasks, questions, and uncertainty. "
                        "Every statement and task must cite source_message_ids from the input. "
                        "Never invent owners, deadlines, or decisions. JSON Schema: "
                        + json.dumps(
                            SlackDiscussionAnalysis.model_json_schema(), ensure_ascii=False
                        )
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(prepared.payload, ensure_ascii=False, sort_keys=True),
                },
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": self._settings.deepseek_max_output_tokens,
            "thinking": {"type": self._settings.deepseek_thinking_mode},
        }
        response = self._transport.post(
            f"{self._settings.deepseek_base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {self._settings.deepseek_api_key}",
                "Content-Type": "application/json",
            },
            json_payload=request_payload,
            timeout=self._settings.deepseek_timeout_seconds,
        )
        if response.status_code == 401:
            raise DeepSeekError("DeepSeek 拒绝认证（HTTP 401）。")
        if response.status_code == 429:
            raise DeepSeekError("DeepSeek 请求受限（HTTP 429）。")
        if response.status_code >= 500:
            raise DeepSeekError("DeepSeek 服务暂不可用（HTTP 5xx）。")
        if response.status_code < 200 or response.status_code >= 300:
            raise DeepSeekError(f"DeepSeek 请求失败（HTTP {response.status_code}）。")
        raw = _extract_content(response.payload)
        try:
            analysis = SlackDiscussionAnalysis.model_validate_json(raw)
        except ValidationError as exc:
            raise DeepSeekError("DeepSeek 结构化输出未通过 Pydantic 验证。") from exc
        return _validate_sources(analysis, prepared.source_message_ids)


def _extract_content(payload: object) -> str:
    if not isinstance(payload, Mapping):
        raise DeepSeekError("DeepSeek 响应结构无效。")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], Mapping):
        raise DeepSeekError("DeepSeek 响应缺少 choices。")
    choice = choices[0]
    if choice.get("finish_reason") == "length":
        raise DeepSeekError("DeepSeek 响应因长度限制被截断。")
    message = choice.get("message")
    if not isinstance(message, Mapping) or not isinstance(message.get("content"), str):
        raise DeepSeekError("DeepSeek 响应缺少结构化 content。")
    return str(message["content"])


def _validate_sources(
    analysis: SlackDiscussionAnalysis, valid_source_ids: frozenset[str]
) -> SlackDiscussionAnalysis:
    errors = list(analysis.validation_errors)
    invalid_texts: list[str] = []

    def valid(statement: SlackAnalysisStatement) -> bool:
        if set(statement.source_message_ids).issubset(valid_source_ids):
            return True
        errors.append("analysis item cited a source_message_id absent from the request")
        invalid_texts.append(f"来源引用无效，未提升为已确认内容：{statement.text}")
        return False

    return analysis.model_copy(
        update={
            "confirmed_facts": tuple(item for item in analysis.confirmed_facts if valid(item)),
            "confirmed_decisions": tuple(
                item for item in analysis.confirmed_decisions if valid(item)
            ),
            "candidate_tasks": tuple(item for item in analysis.candidate_tasks if valid(item)),
            "proposed_ideas": tuple(item for item in analysis.proposed_ideas if valid(item)),
            "waiting_for_user": tuple(item for item in analysis.waiting_for_user if valid(item)),
            "waiting_for_others": tuple(
                item for item in analysis.waiting_for_others if valid(item)
            ),
            "unresolved_questions": tuple(
                item for item in analysis.unresolved_questions if valid(item)
            ),
            "uncertainty_notes": (*analysis.uncertainty_notes, *invalid_texts),
            "validation_errors": tuple(errors),
        }
    )
