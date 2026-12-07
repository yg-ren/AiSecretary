from dataclasses import dataclass
from datetime import datetime

from secretary.errors import MicrosoftAuthenticationError, MicrosoftConfigurationError
from secretary.microsoft.adapters import MicrosoftCalendarAdapter, MicrosoftMailAdapter
from secretary.microsoft.graph import GraphHttpClient
from secretary.models import CalendarEvent, EmailMessage


@dataclass(frozen=True)
class MicrosoftDataAdapter:
    mail: MicrosoftMailAdapter
    calendar: MicrosoftCalendarAdapter
    account_label: str | None

    def list_recent_emails(self, start: datetime, end: datetime) -> list[EmailMessage]:
        return self.mail.list_recent_emails(start, end)

    def list_intake_emails(self, start: datetime, end: datetime) -> list[EmailMessage]:
        return self.mail.list_intake_emails(start, end)

    def list_calendar_events(self, start: datetime, end: datetime) -> list[CalendarEvent]:
        return self.calendar.list_calendar_events(start, end)


def interactive_graph_adapter(client_id: str | None) -> MicrosoftDataAdapter:
    """Interactive sign-in for one read-only brief. The token stays in process memory."""
    if not client_id:
        raise MicrosoftConfigurationError("Set MICROSOFT_CLIENT_ID to your public client app ID.")
    try:
        import msal
    except ImportError as exc:
        raise MicrosoftConfigurationError(
            'Install the optional dependency with pip install ".[graph]".'
        ) from exc

    client = msal.PublicClientApplication(
        client_id, authority="https://login.microsoftonline.com/common"
    )
    flow = client.initiate_device_flow(scopes=["User.Read", "Mail.Read", "Calendars.Read"])
    if "user_code" not in flow:
        raise MicrosoftAuthenticationError("Microsoft device login could not be started.")
    print(flow["message"], flush=True)
    result = client.acquire_token_by_device_flow(flow)
    token = result.get("access_token")
    if not token:
        raise MicrosoftAuthenticationError("Microsoft sign-in did not grant read access.")

    class SessionToken:
        def acquire_access_token(self) -> str:
            return token

    graph = GraphHttpClient(SessionToken())
    base_url = "https://graph.microsoft.com/v1.0"
    return MicrosoftDataAdapter(
        MicrosoftMailAdapter(graph, base_url), MicrosoftCalendarAdapter(graph, base_url), None
    )
