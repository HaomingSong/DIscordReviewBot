# Discord GitHub Reviewer Bot

Local v0.1 implementation for a Discord slash-command bot that links Discord
users to GitHub through GitHub Device Flow, maintains local reviewer
assignments, indexes channel history, and serves cached reviewer reports.

## Local Setup

```bash
uv sync
cp .env.example .env
uv run python -m reviewer_bot
```

Enable Message Content Intent in the Discord Developer Portal. `/ask` and
passive chat-claim detection require access to channel message content.

Run tests:

```bash
uv run pytest
uv run ruff check .
```

Logs are written to both stderr and `logs/`:

- `logs/app.log`: full application log.
- `logs/github.log`: GitHub sync and GitHub HTTP traffic.
- `logs/llm.log`: LLM evaluation and report generation calls.
- `logs/discord.log`: Discord gateway, commands, and message indexing.
- `logs/scheduler.log`: APScheduler and scheduled job coordination.

Each file rotates at `LOG_MAX_BYTES` and keeps `LOG_BACKUP_COUNT` backups.

Slash command exposure is controlled by `DISCORD_ENABLED_COMMANDS`. The default
public surface is:

```env
DISCORD_ENABLED_COMMANDS=assign,review-report,assignments
```

Set `DISCORD_ENABLED_COMMANDS=all` only when development commands such as
`/link-github`, `/ask`, and `/help` should be synced to Discord.

See `planv0_1.md` for the v0.1 implementation contract.

## GitHub Sync and Reports

Public GitHub repository reads are anonymous in v0.1. The bot does not use a
global GitHub PAT for `/review-report`, so organization classic-PAT policies do
not block report generation.

On startup, the bot starts a background GitHub sync loop for
`GITHUB_DEFAULT_REPO`. Requests are rate-limited by
`GITHUB_ANONYMOUS_REQUEST_INTERVAL_SECONDS`; the default `65` seconds stays
below GitHub's unauthenticated REST API limit of 60 requests per hour per
originating IP. `/review-report` reads the local SQLite cache only. It does not
fetch GitHub or call the LLM during the Discord command.

New or changed open issues/PRs are queued in SQLite for sequential LLM
evaluation. The worker classifies each item into the six report sections, writes
a summary/action/score, and the report sorts items by score inside each section.

## GitHub Account Linking

`/link-github` uses GitHub Device Flow by default. It does not require a public
callback URL. Users receive a GitHub verification URL and one-time code in an
ephemeral Discord response.

`/assign` is local-only in v0.1. It records the Discord user's assignment in the
bot database and posts the updated assignment list in Discord. GitHub assignees
set manually on the GitHub issue/PR page are picked up by the background sync;
if the GitHub login is linked to a Discord user, assignment output mentions the
Discord user without pinging them.
