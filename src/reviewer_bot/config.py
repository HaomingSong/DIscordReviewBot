from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _split_csv(value: str | list[str] | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [item.strip() for item in value if item.strip()]
    return [item.strip() for item in value.split(",") if item.strip()]


KNOWN_DISCORD_COMMANDS = {
    "link-github",
    "assign",
    "assignments",
    "review-report",
    "ask",
    "help",
}
DEFAULT_ENABLED_DISCORD_COMMANDS = "assign,review-report,assignments"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    discord_token: str = ""
    discord_application_id: int | None = None
    discord_guild_id: int | None = None
    discord_channel_id: int | None = None
    discord_enabled_commands: str = DEFAULT_ENABLED_DISCORD_COMMANDS

    github_default_repo: str = ""
    github_repos: str = ""

    github_oauth_client_id: str = ""
    github_oauth_client_secret: str = ""
    github_oauth_flow: str = "device"
    github_oauth_callback_url: str = "http://localhost:8080/oauth/github/callback"
    oauth_state_ttl_seconds: int = 600

    local_http_host: str = "127.0.0.1"
    local_http_port: int = 8080

    llm_provider: str = "deepseek"
    llm_base_url: str = "https://api.deepseek.com"
    llm_model: str = "deepseek-v4-flash"
    llm_api_key: str = ""
    llm_temperature: float = 0.2
    llm_max_output_tokens: int = 12000

    database_url: str = "sqlite:///data/reviewer_bot.sqlite3"
    reports_dir: Path = Path("reports")
    reports_max_markdown_files: int = 10
    discord_history_backfill_limit: int = 1000
    discord_soft_claim_ttl_days: int = 14
    github_sync_interval_seconds: int = 3600
    github_anonymous_request_interval_seconds: float = 65.0
    llm_worker_poll_seconds: int = 5
    scheduler_test_interval_seconds: int | None = None
    log_level: str = "INFO"
    log_dir: Path = Path("logs")
    log_max_bytes: int = 10 * 1024 * 1024
    log_backup_count: int = 10

    http_proxy: str | None = None
    https_proxy: str | None = None
    all_proxy: str | None = None
    no_proxy: str | None = None

    @field_validator(
        "discord_application_id",
        "discord_guild_id",
        "discord_channel_id",
        "scheduler_test_interval_seconds",
        mode="before",
    )
    @classmethod
    def empty_string_to_none(cls, value):
        if value == "":
            return None
        return value

    @field_validator("http_proxy", "https_proxy", "all_proxy", "no_proxy", mode="before")
    @classmethod
    def empty_proxy_to_none(cls, value):
        if value == "":
            return None
        return value

    @property
    def configured_repos(self) -> list[str]:
        repos = _split_csv(self.github_repos)
        if self.github_default_repo and self.github_default_repo not in repos:
            repos.insert(0, self.github_default_repo)
        return repos

    @property
    def enabled_discord_commands(self) -> set[str]:
        commands = {command.lower() for command in _split_csv(self.discord_enabled_commands)}
        if "all" in commands:
            return set(KNOWN_DISCORD_COMMANDS)
        return commands & KNOWN_DISCORD_COMMANDS

    @property
    def unknown_discord_commands(self) -> set[str]:
        commands = {command.lower() for command in _split_csv(self.discord_enabled_commands)}
        if "all" in commands:
            return set()
        return commands - KNOWN_DISCORD_COMMANDS

    @property
    def discord_proxy(self) -> str | None:
        proxy = self.https_proxy or self.http_proxy
        if proxy and proxy.startswith(("http://", "https://")):
            return proxy
        return None


def apply_proxy_environment(settings: Settings) -> None:
    proxy_values = {
        "http_proxy": settings.http_proxy,
        "https_proxy": settings.https_proxy,
        "all_proxy": settings.all_proxy,
        "no_proxy": settings.no_proxy,
    }
    for key, value in proxy_values.items():
        if not value:
            continue
        os.environ[key] = value
        os.environ[key.upper()] = value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
