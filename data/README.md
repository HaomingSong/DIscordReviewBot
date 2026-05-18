# Reviewer Bot Data Directory

This directory stores local runtime state for the reviewer bot.

Default database URL:

```env
DATABASE_URL=sqlite:///data/reviewer_bot.sqlite3
```

Runtime files:

- `reviewer_bot.sqlite3`: primary SQLite database.
- `reviewer_bot.sqlite3-wal`: SQLite write-ahead log file.
- `reviewer_bot.sqlite3-shm`: SQLite shared-memory file for WAL mode.

Do not edit SQLite database files manually while the bot is running.

Generated Markdown reports live in `REPORTS_DIR`, which defaults to `reports/`
at the repository root. Filenames use UTC timestamps, for example
`review-report-20260518T021530123456Z.md`. The bot keeps the newest
`REPORTS_MAX_MARKDOWN_FILES` Markdown reports and deletes older matching
`review-report-*.md` files after each new report is generated.

## Maintenance

Use the local maintenance command from the repository root:

```bash
uv run reviewer-bot-db list
uv run reviewer-bot-db clear assignments --yes
uv run reviewer-bot-db clear all --yes --vacuum
uv run reviewer-bot-db rebuild-fts
```

`--yes` is required for destructive cleanup. `discord_messages_fts` is a derived
SQLite full-text search index; clear `discord_messages` to remove stored Discord
history, or run `rebuild-fts` to rebuild the index from retained messages.

## Table Overview

| Table | Purpose | Cleanup target |
|---|---|---|
| `users` | Stores Discord-to-GitHub account links created by `/link-github`. | `users` |
| `oauth_states` | Stores temporary OAuth callback or GitHub Device Flow state. | `oauth_states` |
| `github_items` | Caches GitHub issue and PR metadata used by reports and assignments. | `github_items` |
| `item_evaluations` | Caches LLM classification, summary, action, and score per GitHub item. | `item_evaluations` |
| `assignments` | Stores active or inactive reviewer claims from `/assign`, Discord soft claims, and GitHub assignees. | `assignments` |
| `discord_messages` | Stores indexed Discord channel messages for `/ask` and soft-claim detection. | `discord_messages` |
| `discord_messages_fts` | Derived SQLite FTS5 index over `discord_messages.content`. | Use `rebuild-fts` |
| `report_runs` | Stores generated report run metadata and delivery details. | `report_runs` |
| `report_items` | Stores per-report item snapshots included in each generated report. | `report_items` |
| `sync_cursors` | Stores sync/report cursors and cached aggregate counters. | `sync_cursors` |
| `scheduler_locks` | Stores distributed-style locks for scheduled jobs. | `scheduler_locks` |

The old `repos` registry table has been removed. Repository configuration now
comes from `.env` values such as `GITHUB_DEFAULT_REPO` and `GITHUB_REPOS`.

## Schema

### `users`

| Field | Type | Notes |
|---|---|---|
| `id` | Integer | Primary key. |
| `discord_user_id` | String(64) | Unique Discord user ID; indexed. |
| `discord_display_name` | String(255) | Display name captured during GitHub linking. |
| `github_id` | String(64) | GitHub numeric account ID as a string. |
| `github_login` | String(255) | GitHub username; indexed. |
| `github_profile_url` | String(1024) | GitHub profile URL. |
| `github_primary_email` | String(320), nullable | Primary GitHub email returned by OAuth. |
| `github_email_verified` | Boolean | Whether the primary email was verified. |
| `verified_at` | DateTime(timezone=True) | Last successful GitHub verification time. |
| `created_at` | DateTime(timezone=True) | Local creation time. |
| `updated_at` | DateTime(timezone=True) | Local update time. |

### `oauth_states`

| Field | Type | Notes |
|---|---|---|
| `state` | String(255) | Primary key; OAuth state or GitHub Device Flow device code. |
| `discord_user_id` | String(64) | Discord user that started the auth flow; indexed. |
| `discord_display_name` | String(255) | Display name captured when auth started. |
| `guild_id` | String(64), nullable | Discord guild ID where auth started. |
| `channel_id` | String(64), nullable | Discord channel ID where auth started. |
| `created_at` | DateTime(timezone=True) | Auth state creation time. |
| `expires_at` | DateTime(timezone=True) | Auth state expiration time. |
| `used_at` | DateTime(timezone=True), nullable | Time the auth state was consumed. |

### `github_items`

| Field | Type | Notes |
|---|---|---|
| `id` | Integer | Primary key. |
| `repo_full_name` | String(511) | Repository full name such as `huggingface/lerobot`; indexed. |
| `github_node_id` | String(255) | GitHub GraphQL node ID when available. |
| `number` | Integer | Issue or PR number; indexed. |
| `type` | String(16) | `issue` or `pr`. |
| `url` | String(1024) | GitHub web URL. |
| `title` | String(1024) | GitHub issue/PR title. |
| `body_excerpt` | Text | Cached body excerpt. |
| `state` | String(32) | GitHub state such as `open` or `closed`. |
| `is_draft` | Boolean | Whether a PR is draft. |
| `merged_at` | DateTime(timezone=True), nullable | PR merge time. |
| `closed_at` | DateTime(timezone=True), nullable | Issue/PR close time. |
| `labels_json` | Text | JSON array of label names. |
| `assignees_json` | Text | JSON array of GitHub assignee logins. |
| `author_login` | String(255) | GitHub author login. |
| `created_at_github` | DateTime(timezone=True), nullable | GitHub creation time. |
| `updated_at_github` | DateTime(timezone=True), nullable | GitHub update time. |
| `last_synced_at` | DateTime(timezone=True) | Local sync time. |

Constraint: unique pair `repo_full_name`, `number`.

### `item_evaluations`

| Field | Type | Notes |
|---|---|---|
| `id` | Integer | Primary key. |
| `repo_full_name` | String(511) | Repository full name; indexed. |
| `item_number` | Integer | Issue or PR number; indexed. |
| `item_type` | String(16) | `issue` or `pr`. |
| `content_hash` | String(64) | Hash of content used to detect stale LLM output. |
| `status` | String(32) | `pending`, `processing`, `completed`, `failed`, or `skipped`; indexed. |
| `section` | String(255) | Reviewer report category; indexed. |
| `score` | Integer | Internal ranking score from LLM output; indexed. |
| `summary` | Text | LLM reviewer-facing summary. |
| `suggested_action` | Text | LLM suggested reviewer action. |
| `error` | Text | Last processing error, if any. |
| `attempts` | Integer | Processing attempt count. |
| `created_at` | DateTime(timezone=True) | Local creation time. |
| `updated_at` | DateTime(timezone=True) | Local update time. |
| `started_at` | DateTime(timezone=True), nullable | Current/last processing start time. |
| `completed_at` | DateTime(timezone=True), nullable | Successful completion time. |

Constraint: unique pair `repo_full_name`, `item_number`.

### `assignments`

| Field | Type | Notes |
|---|---|---|
| `id` | Integer | Primary key. |
| `repo_full_name` | String(511) | Repository full name; indexed. |
| `item_number` | Integer | Issue or PR number; indexed. |
| `item_type` | String(16) | `issue` or `pr`. |
| `discord_user_id` | String(64), nullable | Discord reviewer user ID; indexed. |
| `discord_display_name` | String(255) | Discord display name at claim time. |
| `github_login` | String(255), nullable | GitHub reviewer login; indexed. |
| `source` | String(32) | `discord_manual`, `discord_soft_claim`, or `github:<login>`; indexed. |
| `status` | String(32) | `active` or `inactive`; indexed. |
| `claimed_at` | DateTime(timezone=True) | Initial claim time. |
| `expires_at` | DateTime(timezone=True), nullable | Expiration time for soft claims. |
| `updated_at` | DateTime(timezone=True) | Local update time. |

Constraint: unique triple `repo_full_name`, `item_number`, `source`.

### `discord_messages`

| Field | Type | Notes |
|---|---|---|
| `id` | Integer | Primary key. |
| `message_id` | String(64) | Discord message ID; unique and indexed. |
| `guild_id` | String(64), nullable | Discord guild/server ID. |
| `channel_id` | String(64) | Discord channel ID; indexed. |
| `author_id` | String(64) | Discord author user ID; indexed. |
| `author_display_name` | String(255) | Author display name at indexing time. |
| `content` | Text | Raw message content. |
| `referenced_items_json` | Text | JSON array of parsed GitHub issue/PR references. |
| `created_at_discord` | DateTime(timezone=True) | Discord message creation time. |
| `indexed_at` | DateTime(timezone=True) | Local indexing time. |

### `discord_messages_fts`

| Field | Type | Notes |
|---|---|---|
| `rowid` | Integer | Mirrors `discord_messages.id`. |
| `content` | Text | Indexed copy of `discord_messages.content`. |

This is a virtual FTS5 table created by migration code. Insert, update, and
delete triggers keep it synchronized with `discord_messages`.

### `report_runs`

| Field | Type | Notes |
|---|---|---|
| `id` | Integer | Primary key. |
| `repo_full_name` | String(511) | Repository full name; indexed. |
| `range_start` | DateTime(timezone=True), nullable | Start of report range. |
| `range_end` | DateTime(timezone=True), nullable | End of report range. |
| `status` | String(32) | Report lifecycle status such as `generated` or `completed`. |
| `discord_channel_id` | String(64), nullable | Channel where report was delivered. |
| `discord_message_id` | String(64), nullable | Discord message ID for delivered report. |
| `markdown_path` | String(1024), nullable | Local generated Markdown file path. |
| `attachment_url` | String(2048), nullable | Discord attachment URL after delivery. |
| `summary_json` | Text | Serialized `ReportOutput` JSON. |
| `llm_provider` | String(255) | LLM provider name, if recorded. |
| `llm_model` | String(255) | LLM model name, if recorded. |
| `input_tokens` | Integer, nullable | Input token count, if recorded. |
| `output_tokens` | Integer, nullable | Output token count, if recorded. |
| `created_at` | DateTime(timezone=True) | Local creation time. |
| `completed_at` | DateTime(timezone=True), nullable | Delivery completion time. |

### `report_items`

| Field | Type | Notes |
|---|---|---|
| `id` | Integer | Primary key. |
| `report_run_id` | Integer | Parent `report_runs.id`; indexed. |
| `repo_full_name` | String(511) | Repository full name; indexed. |
| `item_number` | Integer | Issue or PR number. |
| `item_type` | String(16) | `issue` or `pr`. |
| `section` | String(255) | Report category; indexed. |
| `priority` | String(64) | Stored ranking value from report generation. |
| `summary` | Text | Report item summary. |
| `suggested_action` | Text | Suggested action snapshot. |
| `url` | String(1024) | GitHub web URL. |

### `sync_cursors`

| Field | Type | Notes |
|---|---|---|
| `id` | Integer | Primary key. |
| `repo_full_name` | String(511) | Repository full name; indexed. |
| `cursor_name` | String(255) | Cursor key such as `last_github_sync_at`. |
| `cursor_value` | String(1024) | Cursor value serialized as text. |
| `updated_at` | DateTime(timezone=True) | Local update time. |

Constraint: unique pair `repo_full_name`, `cursor_name`.

### `scheduler_locks`

| Field | Type | Notes |
|---|---|---|
| `lock_name` | String(255) | Primary key. |
| `locked_until` | DateTime(timezone=True) | Lock expiration time. |
| `owner` | String(255) | Host/process owner label. |
| `updated_at` | DateTime(timezone=True) | Local update time. |
