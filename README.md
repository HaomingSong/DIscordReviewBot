# Discord GitHub Reviewer Bot

[![CI](https://github.com/HaomingSong/DIscordReviewBot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/HaomingSong/DIscordReviewBot/actions/workflows/ci.yml)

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

## Docker Setup

The Docker deployment runs one long-lived bot process. The process owns Discord
gateway handling, GitHub sync, LLM evaluation, scheduled reports, and SQLite
access, so the compose file intentionally does not split workers into separate
services.

```bash
cp .env.example .env
mkdir -p data reports logs
docker compose build
docker compose up -d
docker compose logs -f bot
```

On Linux hosts, the container runs as UID/GID `10001`. If bind-mounted state
directories are not writable, run:

```bash
sudo chown -R 10001:10001 data reports logs
```

The compose file persists SQLite state, generated Markdown reports, and rotated
logs through bind mounts:

- `./data` -> `/app/data`
- `./reports` -> `/app/reports`
- `./logs` -> `/app/logs`

Run database maintenance through the same image:

```bash
docker compose run --rm bot reviewer-bot-db list
docker compose run --rm bot reviewer-bot-db clear assignments --yes
```

## Database Maintenance

Local database maintenance is available through `reviewer-bot-db`. Run it with
`uv` during local development:

```bash
uv run reviewer-bot-db list
uv run reviewer-bot-db clear assignments --yes
uv run reviewer-bot-db clear github_items --yes
uv run reviewer-bot-db clear all --yes --vacuum
uv run reviewer-bot-db rebuild-fts
```

Command summary:

- `uv run reviewer-bot-db list`: list every independently clearable table.
- `uv run reviewer-bot-db clear <table> --yes`: delete all rows from one table.
- `uv run reviewer-bot-db clear all --yes`: delete all rows from all clearable tables.
- `uv run reviewer-bot-db clear all --yes --vacuum`: clear all rows and compact SQLite storage.
- `uv run reviewer-bot-db rebuild-fts`: rebuild the derived Discord message search index.

The `--yes` flag is required for destructive cleanup. Valid `<table>` targets
are `oauth_states`, `users`, `github_items`, `item_evaluations`, `assignments`,
`discord_messages`, `report_runs`, `report_items`, `sync_cursors`, and
`scheduler_locks`.

`discord_messages_fts` is a derived SQLite full-text search index. Do not clear
it as an independent source of truth. Clear `discord_messages` to remove stored
Discord history, or use `rebuild-fts` to rebuild the index from retained
messages.

When running in Docker, use the same command through the bot service:

```bash
docker compose run --rm bot reviewer-bot-db list
docker compose run --rm bot reviewer-bot-db clear assignments --yes
docker compose run --rm bot reviewer-bot-db rebuild-fts
```

See `data/README.md` for the current table inventory and field-level schema.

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

Markdown reports are written to `REPORTS_DIR` with UTC timestamp filenames such
as `review-report-20260518T021530123456Z.md`. The directory keeps the newest
`REPORTS_MAX_MARKDOWN_FILES` reports, defaulting to `10`.

## GitHub Account Linking

`/link-github` uses GitHub Device Flow by default. It does not require a public
callback URL. Users receive a GitHub verification URL and one-time code in an
ephemeral Discord response.

`/assign` is local-only in v0.1. It requires the Discord user to link a GitHub
account first, records the assignment in the bot database, and creates a review
thread for the issue/PR. GitHub assignees set manually on the GitHub issue/PR
page are picked up by the background sync; if the GitHub login is linked to a
Discord user, assignment output mentions the Discord user without pinging them.
