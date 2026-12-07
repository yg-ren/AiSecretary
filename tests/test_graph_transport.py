from collections.abc import Mapping
from typing import Any

import pytest
import requests

from secretary.errors import (
    GraphError,
    GraphHttpError,
    GraphInvalidResponseError,
    GraphTimeoutError,
)
from secretary.microsoft.graph import GraphHttpClient, RequestsGraphTransport


class FakeTokenProvider:
    def acquire_access_token(self) -> str:
        return "secret-access-token"


class FakeResponse:
    def __init__(
        self,
        status_code: int,
        payload: Any = None,
        *,
        headers: Mapping[str, str] | None = None,
        json_error: Exception | None = None,
    ) -> None:
        self.status_code = status_code
        self.payload = payload
        self.headers = headers or {}
        self.json_error = json_error

    def json(self) -> Any:
        if self.json_error:
            raise self.json_error
        return self.payload


class FakeTransport:
    def __init__(self, responses: list[FakeResponse]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, Mapping[str, str], Mapping[str, str] | None, float]] = []

    def get(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        params: Mapping[str, str] | None,
        timeout: float,
    ) -> FakeResponse:
        self.calls.append((url, headers, params, timeout))
        return self.responses.pop(0)


@pytest.mark.parametrize("status", [401, 403, 404, 500, 503])
def test_graph_http_errors_are_safe_and_typed(status: int) -> None:
    client = GraphHttpClient(
        FakeTokenProvider(), transport=FakeTransport([FakeResponse(status, {"private": "body"})])
    )

    with pytest.raises(GraphHttpError) as error:
        client.get_json("https://graph.microsoft.com/v1.0/me")

    assert error.value.status_code == status
    assert "secret-access-token" not in str(error.value)
    assert "private" not in str(error.value)


def test_graph_429_honors_retry_after_with_bounded_retries() -> None:
    transport = FakeTransport(
        [
            FakeResponse(429, {}, headers={"Retry-After": "3"}),
            FakeResponse(200, {"value": []}),
        ]
    )
    sleeps: list[float] = []
    client = GraphHttpClient(
        FakeTokenProvider(), transport=transport, sleeper=sleeps.append, max_rate_limit_retries=1
    )

    assert client.get_json("https://graph.microsoft.com/v1.0/me") == {"value": []}
    assert sleeps == [3.0]
    assert len(transport.calls) == 2


def test_graph_429_stops_after_retry_limit() -> None:
    transport = FakeTransport(
        [FakeResponse(429, {}, headers={"Retry-After": "30"}) for _ in range(3)]
    )
    client = GraphHttpClient(
        FakeTokenProvider(),
        transport=transport,
        sleeper=lambda delay: None,
        max_rate_limit_retries=2,
    )

    with pytest.raises(GraphHttpError) as error:
        client.get_json("https://graph.microsoft.com/v1.0/me")

    assert error.value.status_code == 429
    assert len(transport.calls) == 3


@pytest.mark.parametrize("payload", [["not", "an", "object"], None])
def test_graph_rejects_non_object_json(payload: Any) -> None:
    client = GraphHttpClient(
        FakeTokenProvider(), transport=FakeTransport([FakeResponse(200, payload)])
    )

    with pytest.raises(GraphInvalidResponseError):
        client.get_json("https://graph.microsoft.com/v1.0/me")


def test_graph_rejects_invalid_json() -> None:
    client = GraphHttpClient(
        FakeTokenProvider(),
        transport=FakeTransport([FakeResponse(200, json_error=ValueError("invalid"))]),
    )

    with pytest.raises(GraphInvalidResponseError, match="无效 JSON"):
        client.get_json("https://graph.microsoft.com/v1.0/me")


class TimeoutSession:
    def get(self, *args: object, **kwargs: object) -> None:
        raise requests.Timeout("network detail")


def test_requests_transport_converts_timeout_without_network() -> None:
    transport = RequestsGraphTransport(TimeoutSession())  # type: ignore[arg-type]

    with pytest.raises(GraphTimeoutError, match="请求超时"):
        transport.get("https://graph.microsoft.com", headers={}, params=None, timeout=1)


class ConnectionFailureSession:
    def get(self, *args: object, **kwargs: object) -> None:
        raise requests.ConnectionError("private network detail")


def test_requests_transport_converts_connection_failure_without_details() -> None:
    transport = RequestsGraphTransport(ConnectionFailureSession())  # type: ignore[arg-type]

    with pytest.raises(GraphError) as error:
        transport.get("https://graph.microsoft.com", headers={}, params=None, timeout=1)

    assert "private network detail" not in str(error.value)
