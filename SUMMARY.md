# Source and verification

The public package contains the mail, calendar and discussion analysis pipelines from the personal desktop application. It includes a small command-line interface, a separate SQLite schema for optional demo storage and an in-memory Microsoft sign-in for a single read-only brief.

| Module | Input | Result |
| --- | --- | --- |
| `secretary.brief` | Normalized mail, events and a local date | A Chinese Markdown brief with source references, candidate actions and unresolved fields |
| `secretary.slack.service` | A workspace, users, channels and timestamped messages | Thread summaries, decisions, mentions, proposed tasks and open questions |
| `secretary.slack.deepseek` | Messages in an explicitly selected discussion | Validated structured output, including uncertainty notes for unrecognized citations |
| `secretary.microsoft` | A delegated Graph session | Read-only normalized inbox and calendar records |

The 74 offline tests exercise fixture parsing, typed provider output, unknown source IDs, edited and deleted messages, SQLite isolation and Graph responses. Network connections are blocked during these tests. The three default commands were also exercised from an unpacked wheel. Live Microsoft sign-in and paid model inference were not exercised for this release.
