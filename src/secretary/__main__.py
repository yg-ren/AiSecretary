import argparse
import os
import sqlite3
from datetime import date, datetime
from pathlib import Path

from secretary.brief import generate_daily_brief, render_markdown
from secretary.config import SecretarySettings
from secretary.errors import SecretaryError
from secretary.slack.deepseek import DeepSeekSlackAnalysisProvider
from secretary.slack.providers import RuleBasedSlackAnalysisProvider, SlackDiscussionInput
from secretary.slack.service import build_slack_adapter, generate_slack_brief, render_slack_brief


def example_thread(settings: SecretarySettings) -> SlackDiscussionInput:
    """The first Atlas planning thread from the bundled fictional workspace."""
    adapter = build_slack_adapter(settings)
    channel_id = "C-FIX-PROJECT"
    root_id = "M-FIX-100"
    messages = adapter.list_messages(
        datetime(2026, 8, 3, tzinfo=settings.timezone_info),
        datetime(2026, 8, 4, tzinfo=settings.timezone_info),
        (channel_id,),
    )
    return SlackDiscussionInput(
        workspace_id="W-FIX-ORBIT",
        channel_id=channel_id,
        channel_name="project-atlas",
        thread_id=root_id,
        messages=tuple(m for m in messages if m.id == root_id or m.thread_root_id == root_id),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="AiSecretary public edition")
    commands = parser.add_subparsers(dest="command", required=True)
    brief = commands.add_parser("brief", help="Chinese mail and calendar brief")
    brief.add_argument("--date", type=date.fromisoformat)
    brief.add_argument(
        "--graph", action="store_true", help="Sign in for read-only Microsoft Graph data"
    )
    slack = commands.add_parser("slack", help="Chinese discussion brief")
    slack.add_argument("--date", type=date.fromisoformat, default=date(2026, 8, 3))
    slack.add_argument("--database", type=Path, help="An optional SQLite file for demo results")
    thread = commands.add_parser("thread", help="Analyze a bundled fictional thread")
    thread.add_argument("--provider", choices=("rules", "deepseek"), default="rules")
    args = parser.parse_args()
    settings = SecretarySettings()
    try:
        if args.command == "brief":
            if args.graph:
                from secretary.microsoft.runtime import interactive_graph_adapter

                adapter = interactive_graph_adapter(os.environ.get("MICROSOFT_CLIENT_ID"))
                result = generate_daily_brief(settings, args.date, adapter=adapter)
            else:
                result = generate_daily_brief(settings, args.date or date(2026, 8, 4))
            print(render_markdown(result))
        elif args.command == "slack":
            settings = SecretarySettings(database_path=args.database)
            print(render_slack_brief(generate_slack_brief(settings, args.date)))
        else:
            discussion = example_thread(settings)
            provider = RuleBasedSlackAnalysisProvider()
            if args.provider == "deepseek":
                cloud = SecretarySettings(
                    slack_analyzer="deepseek",
                    deepseek_api_key=os.environ.get("DEEPSEEK_API_KEY"),
                    deepseek_model=os.environ.get("DEEPSEEK_MODEL"),
                    slack_allowed_channels=(discussion.channel_id,),
                    ai_allow_cloud_slack_data=True,
                )
                provider = DeepSeekSlackAnalysisProvider(cloud)
            print(provider.analyze_discussion(discussion).model_dump_json(indent=2))
    except (SecretaryError, OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
