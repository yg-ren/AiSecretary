import json
from datetime import UTC, datetime

import pytest

from secretary.config import SecretarySettings
from secretary.errors import CloudDataPermissionError, DeepSeekError
from secretary.slack.deepseek import (
    DeepSeekHttpResponse,
    DeepSeekSlackAnalysisProvider,
    FakeDeepSeekTransport,
    prepare_cloud_discussion,
)
from secretary.slack.models import SlackMessage, SlackMessageAnalysis
from secretary.slack.providers import (
    RuleBasedSlackAnalysisProvider,
    SlackDiscussionAnalysis,
    SlackDiscussionInput,
)


def _discussion(*, channel_id: str = "C-FIX-ALLOWED", is_dm: bool = False, text: str = "hello"):
    return SlackDiscussionInput(
        workspace_id="W-FIX",
        channel_id=channel_id,
        channel_name="allowed",
        thread_id="T-FIX",
        is_dm=is_dm,
        messages=(
            SlackMessage(
                id="M-FIX-1",
                channel_id=channel_id,
                user_id="U-FIX-A",
                posted_at=datetime(2026, 8, 4, 12, tzinfo=UTC),
                text=text,
            ),
        ),
    )


def _settings(**updates) -> SecretarySettings:
    defaults = {
        "slack_analyzer": "deepseek",
        "slack_allowed_channels": ("C-FIX-ALLOWED",),
        "deepseek_api_key": "fixture-secret-key",
        "deepseek_model": "fixture-model",
        "ai_allow_cloud_slack_data": True,
    }
    defaults.update(updates)
    return SecretarySettings(**defaults)


def _success_payload(**analysis_updates) -> DeepSeekHttpResponse:
    content = SlackDiscussionAnalysis(
        summary="虚构结构化摘要",
        source_message_ids=("M-FIX-1",),
        **analysis_updates,
    ).model_dump_json()
    return DeepSeekHttpResponse(
        200,
        {"choices": [{"finish_reason": "stop", "message": {"content": content}}]},
    )


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"deepseek_api_key": None}, "DEEPSEEK_API_KEY"),
        ({"ai_allow_cloud_slack_data": False}, "AI_ALLOW_CLOUD_SLACK_DATA"),
        ({"deepseek_model": None}, "DEEPSEEK_MODEL"),
        ({"slack_analyzer": "rule-based"}, "未明确选择"),
    ],
)
def test_cloud_analysis_requires_all_explicit_gates(updates, message) -> None:
    provider = DeepSeekSlackAnalysisProvider(
        _settings(**updates), transport=FakeDeepSeekTransport(_success_payload())
    )
    with pytest.raises(CloudDataPermissionError, match=message):
        provider.analyze_discussion(_discussion())


def test_cloud_preprocessor_enforces_allowlist_and_no_dm() -> None:
    with pytest.raises(CloudDataPermissionError, match="白名单"):
        prepare_cloud_discussion(_settings(), _discussion(channel_id="C-FIX-NOT-ALLOWED"))
    with pytest.raises(CloudDataPermissionError, match="DM"):
        prepare_cloud_discussion(_settings(), _discussion(is_dm=True))


def test_group_dm_is_rejected_before_any_deepseek_transport_call() -> None:
    transport = FakeDeepSeekTransport(_success_payload())
    provider = DeepSeekSlackAnalysisProvider(_settings(), transport=transport)

    with pytest.raises(CloudDataPermissionError, match="DM"):
        provider.analyze_discussion(_discussion(is_dm=True))

    assert transport.calls == []


def test_preprocessor_redacts_email_strips_url_query_and_removes_attachments() -> None:
    prepared = prepare_cloud_discussion(
        _settings(),
        _discussion(
            text="ask person@example.invalid at https://example.invalid/path?token=fixture"
        ),
    )
    serialized = json.dumps(prepared.payload)
    assert "person@example.invalid" not in serialized
    assert "token=fixture" not in serialized
    assert "[redacted-email]" in serialized
    assert prepared.preview.redactions == 1
    assert prepared.preview.possibly_sensitive
    assert "attachments" not in serialized


def test_preprocessor_deduplicates_filters_bot_deleted_and_truncates() -> None:
    base = _discussion(text="abcdefgh").messages[0]
    discussion = _discussion().model_copy(
        update={
            "messages": (
                base,
                base,
                base.model_copy(update={"id": "M-BOT", "bot_id": "B-FIX"}),
                SlackMessage(
                    id="M-DELETED",
                    channel_id=base.channel_id,
                    posted_at=base.posted_at,
                    deleted=True,
                ),
            )
        }
    )
    prepared = prepare_cloud_discussion(_settings(deepseek_max_input_characters=4), discussion)
    assert prepared.preview.messages == 1
    assert prepared.preview.characters == 4
    assert prepared.preview.truncated


def test_successful_json_output_is_pydantic_validated_and_request_is_minimal() -> None:
    transport = FakeDeepSeekTransport(_success_payload())
    result = DeepSeekSlackAnalysisProvider(_settings(), transport=transport).analyze_discussion(
        _discussion()
    )
    assert result.summary == "虚构结构化摘要"
    _, headers, payload = transport.calls[0]
    assert headers["Authorization"].endswith("fixture-secret-key")
    request_text = json.dumps(payload)
    assert "W-FIX" not in request_text
    assert "U-FIX-A" not in request_text
    assert "fixture-model" in request_text
    assert payload["response_format"] == {"type": "json_object"}


def test_invalid_or_truncated_json_fails_clearly() -> None:
    invalid = DeepSeekHttpResponse(
        200,
        {"choices": [{"finish_reason": "stop", "message": {"content": "not-json"}}]},
    )
    with pytest.raises(DeepSeekError, match="Pydantic"):
        DeepSeekSlackAnalysisProvider(
            _settings(), transport=FakeDeepSeekTransport(invalid)
        ).analyze_discussion(_discussion())
    truncated = DeepSeekHttpResponse(
        200,
        {"choices": [{"finish_reason": "length", "message": {"content": "{}"}}]},
    )
    with pytest.raises(DeepSeekError, match="截断"):
        DeepSeekSlackAnalysisProvider(
            _settings(), transport=FakeDeepSeekTransport(truncated)
        ).analyze_discussion(_discussion())


@pytest.mark.parametrize(("status", "message"), [(401, "401"), (429, "429"), (503, "5xx")])
def test_http_failures_are_sanitized(status: int, message: str) -> None:
    provider = DeepSeekSlackAnalysisProvider(
        _settings(), transport=FakeDeepSeekTransport(DeepSeekHttpResponse(status, {}))
    )
    with pytest.raises(DeepSeekError, match=message) as error:
        provider.analyze_discussion(_discussion(text="private fixture body"))
    assert "private fixture body" not in str(error.value)
    assert "fixture-secret-key" not in str(error.value)


def test_transport_timeout_does_not_expose_key() -> None:
    provider = DeepSeekSlackAnalysisProvider(
        _settings(), transport=FakeDeepSeekTransport(DeepSeekError("DeepSeek 请求超时。"))
    )
    with pytest.raises(DeepSeekError, match="超时") as error:
        provider.analyze_discussion(_discussion())
    assert "fixture-secret-key" not in str(error.value)


def test_nonexistent_source_id_is_downgraded_to_uncertainty() -> None:
    response = _success_payload(
        confirmed_decisions=(
            {"text": "虚构模型声称的决定", "source_message_ids": ["M-NOT-IN-INPUT"]},
        ),
        candidate_tasks=({"text": "虚构模型待办", "source_message_ids": ["M-NOT-IN-INPUT"]},),
    )
    result = DeepSeekSlackAnalysisProvider(
        _settings(), transport=FakeDeepSeekTransport(response)
    ).analyze_discussion(_discussion())
    assert not result.confirmed_decisions
    assert not result.candidate_tasks
    assert result.validation_errors
    assert all("虚构模型" in note for note in result.uncertainty_notes)


def test_rule_based_provider_never_promotes_proposal_to_decision() -> None:
    message = (
        _discussion()
        .messages[0]
        .model_copy(update={"analysis": SlackMessageAnalysis(proposal_text="建议下周再评估")})
    )
    result = RuleBasedSlackAnalysisProvider().analyze_discussion(
        _discussion().model_copy(update={"messages": (message,)})
    )
    assert result.proposed_ideas
    assert not result.confirmed_decisions
