from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field

from secretary.models import SecretaryModel

EXAMPLES = Path(__file__).resolve().parent / "examples"


class SecretarySettings(SecretaryModel):
    timezone: str = "America/New_York"
    fixture_emails_path: Path = EXAMPLES / "emails.json"
    fixture_calendar_path: Path = EXAMPLES / "calendar_events.json"
    slack_workspace_path: Path = EXAMPLES / "slack_workspace.json"
    slack_users_path: Path = EXAMPLES / "slack_users.json"
    slack_channels_path: Path = EXAMPLES / "slack_channels.json"
    slack_messages_path: Path = EXAMPLES / "slack_messages.json"
    slack_current_user_id: str | None = "U-FIX-CURRENT"
    slack_allowed_channels: tuple[str, ...] = ()
    slack_sync_lookback_hours: int = Field(default=24, gt=0)
    slack_raw_message_retention_days: int = Field(default=7, gt=0)
    database_path: Path | None = None

    slack_analyzer: Literal["rule-based", "deepseek"] = "rule-based"
    deepseek_api_key: str | None = Field(default=None, repr=False, exclude=True)
    deepseek_model: str | None = None
    deepseek_base_url: Literal["https://api.deepseek.com"] = "https://api.deepseek.com"
    deepseek_timeout_seconds: float = Field(default=30, gt=0)
    deepseek_max_input_characters: int = Field(default=24_000, gt=0)
    deepseek_max_output_tokens: int = Field(default=2000, gt=0)
    deepseek_thinking_mode: Literal["enabled", "disabled"] = "disabled"
    ai_allow_cloud_slack_data: bool = False
    slack_redact_email_addresses: bool = True

    @property
    def timezone_info(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)
