import time
from collections.abc import Callable, Mapping
from typing import Any, Protocol

import requests

from secretary.errors import (
    GraphError,
    GraphHttpError,
    GraphInvalidResponseError,
    GraphTimeoutError,
)


class GraphTokenProvider(Protocol):
    def acquire_access_token(self) -> str: ...


class HttpResponse(Protocol):
    status_code: int
    headers: Mapping[str, str]

    def json(self) -> Any: ...


class GraphTransport(Protocol):
    def get(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        params: Mapping[str, str] | None,
        timeout: float,
    ) -> HttpResponse: ...


class RequestsGraphTransport:
    def __init__(self, session: requests.Session | None = None) -> None:
        self._session = session or requests.Session()

    def get(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        params: Mapping[str, str] | None,
        timeout: float,
    ) -> HttpResponse:
        try:
            return self._session.get(url, headers=headers, params=params, timeout=timeout)
        except requests.Timeout as exc:
            raise GraphTimeoutError("Microsoft Graph 请求超时。") from exc
        except requests.RequestException as exc:
            raise GraphError("无法连接 Microsoft Graph。") from exc


def _retry_after_seconds(headers: Mapping[str, str]) -> float | None:
    value = headers.get("Retry-After") or headers.get("retry-after")
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _http_error(response: HttpResponse) -> GraphHttpError:
    status = response.status_code
    messages = {
        401: "Microsoft Graph 拒绝了登录凭据；请重新登录。",
        403: "Microsoft Graph 权限不足；请确认只读委托权限和管理员策略。",
        404: "Microsoft Graph 未找到请求的 Outlook 资源。",
        429: "Microsoft Graph 请求过于频繁，已达到有限重试上限。",
    }
    if status >= 500:
        message = "Microsoft Graph 服务暂时不可用。"
    else:
        message = messages.get(status, f"Microsoft Graph 请求失败（HTTP {status}）。")
    return GraphHttpError(status, message, retry_after=_retry_after_seconds(response.headers))


class GraphHttpClient:
    def __init__(
        self,
        token_provider: GraphTokenProvider,
        *,
        transport: GraphTransport | None = None,
        timeout: float = 15.0,
        max_rate_limit_retries: int = 2,
        max_retry_delay: float = 5.0,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self._token_provider = token_provider
        self._transport = transport or RequestsGraphTransport()
        self._timeout = timeout
        self._max_rate_limit_retries = max_rate_limit_retries
        self._max_retry_delay = max_retry_delay
        self._sleeper = sleeper

    def get_json(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        token = self._token_provider.acquire_access_token()
        request_headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            **(headers or {}),
        }
        rate_limit_retries = 0
        while True:
            response = self._transport.get(
                url,
                headers=request_headers,
                params=params,
                timeout=self._timeout,
            )
            if response.status_code == 429 and rate_limit_retries < self._max_rate_limit_retries:
                delay = _retry_after_seconds(response.headers) or 0.0
                self._sleeper(min(delay, self._max_retry_delay))
                rate_limit_retries += 1
                continue
            if not 200 <= response.status_code < 300:
                raise _http_error(response)
            try:
                payload = response.json()
            except (TypeError, ValueError) as exc:
                raise GraphInvalidResponseError("Microsoft Graph 返回了无效 JSON。") from exc
            if not isinstance(payload, dict):
                raise GraphInvalidResponseError("Microsoft Graph JSON 顶层必须是对象。")
            return payload
