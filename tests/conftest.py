import socket
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from secretary.adapters.fixture import FixtureDataAdapter
from secretary.config import SecretarySettings

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "src" / "secretary" / "examples"


@pytest.fixture(autouse=True)
def block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(*args: object, **kwargs: object) -> None:
        raise AssertionError("network access is forbidden during tests")

    class GuardedSocket(socket.socket):
        def connect(self, address: object) -> None:
            denied(address)

        def connect_ex(self, address: object) -> int:
            denied(address)
            return 1

    monkeypatch.setattr(socket, "create_connection", denied)
    monkeypatch.setattr(socket, "socket", GuardedSocket)


@pytest.fixture
def fixed_now() -> datetime:
    return datetime(2026, 8, 4, 9, 30, tzinfo=ZoneInfo("America/New_York"))


@pytest.fixture
def settings(tmp_path: Path) -> SecretarySettings:
    return SecretarySettings(
        database_path=tmp_path / "secretary.sqlite3",
        fixture_emails_path=FIXTURES / "emails.json",
        fixture_calendar_path=FIXTURES / "calendar_events.json",
        slack_current_user_id="U-FIX-CURRENT",
        slack_workspace_path=FIXTURES / "slack_workspace.json",
        slack_users_path=FIXTURES / "slack_users.json",
        slack_channels_path=FIXTURES / "slack_channels.json",
        slack_messages_path=FIXTURES / "slack_messages.json",
    )


@pytest.fixture
def fixture_adapter(settings: SecretarySettings) -> FixtureDataAdapter:
    return FixtureDataAdapter(settings.fixture_emails_path, settings.fixture_calendar_path)
