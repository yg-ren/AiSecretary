from datetime import datetime
from zoneinfo import ZoneInfo

from secretary.slack.base import SlackDataAdapter
from secretary.slack.fixture import FixtureSlackAdapter
from secretary.slack.models import SlackChannelVisibility


def _adapter(settings) -> FixtureSlackAdapter:
    return FixtureSlackAdapter(
        settings.slack_workspace_path,
        settings.slack_users_path,
        settings.slack_channels_path,
        settings.slack_messages_path,
    )


def test_slack_workspace_channel_and_user_fixtures_parse(settings) -> None:
    adapter = _adapter(settings)

    workspaces = adapter.list_workspaces()
    channels = adapter.list_channels(workspaces[0].id)
    users = adapter.list_users(workspaces[0].id)

    assert workspaces[0].id == "W-FIX-ORBIT"
    assert sum(channel.visibility == SlackChannelVisibility.PUBLIC for channel in channels) >= 2
    assert any(channel.visibility == SlackChannelVisibility.PRIVATE for channel in channels)
    assert {user.id for user in users} >= {"U-FIX-CURRENT", "U-FIX-BOT"}


def test_slack_messages_parse_as_aware_and_preserve_metadata(settings) -> None:
    adapter = _adapter(settings)
    zone = ZoneInfo("America/New_York")
    messages = adapter.list_messages(
        datetime(2026, 8, 3, tzinfo=zone),
        datetime(2026, 8, 5, tzinfo=zone),
    )

    assert messages
    assert all(message.posted_at.utcoffset() is not None for message in messages)
    edited = next(message for message in messages if message.id == "M-FIX-107")
    deleted = next(message for message in messages if message.id == "M-FIX-108")
    linked = next(message for message in messages if message.id == "M-FIX-109")
    assert edited.edited and edited.effective_at == edited.edited_at
    assert deleted.deleted and deleted.text == ""
    assert linked.attachments[0].file_name == "atlas-checklist-metadata-only.pdf"


def test_thread_replies_are_sorted_by_effective_time(settings) -> None:
    replies = _adapter(settings).list_thread_replies("M-FIX-100")

    assert [message.effective_at for message in replies] == sorted(
        message.effective_at for message in replies
    )
    assert replies[0].id == "M-FIX-101"
    assert replies[-1].id == "M-FIX-109"


def test_fixture_adapter_is_read_only(settings) -> None:
    adapter: SlackDataAdapter = _adapter(settings)

    for method_name in (
        "post_message",
        "delete_message",
        "update_message",
        "invite_user",
        "create_channel",
        "add_reaction",
    ):
        assert not hasattr(adapter, method_name)
        assert not hasattr(SlackDataAdapter, method_name)


def test_slack_fixture_identifiers_and_links_are_explicitly_fictional(settings) -> None:
    adapter = _adapter(settings)
    workspaces = adapter.list_workspaces()
    channels = adapter.list_channels()
    users = adapter.list_users()
    messages = adapter.list_messages(
        datetime(2026, 8, 3, tzinfo=ZoneInfo("America/New_York")),
        datetime(2026, 8, 5, tzinfo=ZoneInfo("America/New_York")),
    )

    assert all("FIX" in item.id for item in (*workspaces, *channels, *users, *messages))
    assert all(workspace.domain.endswith(".invalid") for workspace in workspaces)
    assert all(user.email is None or user.email.endswith("@example.com") for user in users)
    assert all(
        message.permalink is None or ".example.invalid/" in message.permalink
        for message in messages
    )
    assert all("FIX" in attachment.id for message in messages for attachment in message.attachments)
