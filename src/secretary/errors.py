class SecretaryError(Exception):
    """Expected application error that is safe to show without a traceback."""


class MicrosoftConfigurationError(SecretaryError):
    """Microsoft integration is missing or has unsafe configuration."""


class MicrosoftAuthenticationError(SecretaryError):
    """Microsoft delegated authentication could not be completed."""


class MicrosoftNotLoggedInError(MicrosoftAuthenticationError):
    """No usable delegated login is available in the local application cache."""


class GraphError(SecretaryError):
    """A safe, body-free Microsoft Graph failure."""


class GraphHttpError(GraphError):
    def __init__(self, status_code: int, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


class GraphTimeoutError(GraphError):
    """Microsoft Graph did not respond before the configured timeout."""


class GraphInvalidResponseError(GraphError):
    """Microsoft Graph returned invalid JSON or structurally invalid data."""


class SlackConfigurationError(SecretaryError):
    """Offline Slack fixture configuration is missing or invalid."""


class DeepSeekError(SecretaryError):
    """DeepSeek analysis failed without exposing request content or credentials."""


class CloudDataPermissionError(DeepSeekError):
    """Cloud analysis was blocked by the explicit Slack data egress policy."""
