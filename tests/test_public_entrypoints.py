import sqlite3
import sys
from types import SimpleNamespace

import pytest

from secretary.__main__ import example_thread
from secretary.config import SecretarySettings
from secretary.database import SlackRepository
from secretary.errors import MicrosoftConfigurationError
from secretary.microsoft.runtime import interactive_graph_adapter
from secretary.slack.service import build_slack_adapter


def test_demo_thread_only_contains_the_selected_root_and_replies():
    thread = example_thread(SecretarySettings())
    assert len(thread.messages) > 1
    assert {message.channel_id for message in thread.messages} == {thread.channel_id}
    assert all(
        m.id == thread.thread_id or m.thread_root_id == thread.thread_id for m in thread.messages
    )


def test_an_empty_channel_scope_reads_no_messages(fixed_now):
    from datetime import timedelta

    adapter = build_slack_adapter(SecretarySettings())
    assert adapter.list_messages(fixed_now - timedelta(days=2), fixed_now, ()) == []


def test_existing_unrelated_sqlite_store_remains_intact(tmp_path):
    path = tmp_path / "other.sqlite"
    with sqlite3.connect(path) as handle:
        handle.execute("CREATE TABLE records(id INTEGER)")
        handle.execute("INSERT INTO records VALUES (25)")

    with pytest.raises(ValueError, match="new file"):
        SlackRepository(path).initialize()
    with sqlite3.connect(path) as handle:
        assert handle.execute("SELECT * FROM records").fetchall() == [(25,)]
        assert handle.execute("SELECT name FROM sqlite_master").fetchall() == [("records",)]


def test_graph_brief_requests_read_scopes_only_and_uses_memory(monkeypatch, capsys):
    class DeviceClient:
        def __init__(self, client_id, authority):
            assert client_id == "example-id"
            assert authority == "https://login.microsoftonline.com/common"

        def initiate_device_flow(self, scopes):
            assert set(scopes) == {"User.Read", "Mail.Read", "Calendars.Read"}
            return {"user_code": "fixture", "message": "Example device login"}

        def acquire_token_by_device_flow(self, flow):
            return {"access_token": "example-access-value"}

    monkeypatch.setitem(sys.modules, "msal", SimpleNamespace(PublicClientApplication=DeviceClient))
    adapter = interactive_graph_adapter("example-id")
    assert adapter.account_label is None
    assert capsys.readouterr().out.strip() == "Example device login"


def test_graph_login_requires_own_app_id():
    with pytest.raises(MicrosoftConfigurationError, match="MICROSOFT_CLIENT_ID"):
        interactive_graph_adapter(None)
