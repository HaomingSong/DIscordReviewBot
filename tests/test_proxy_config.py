from __future__ import annotations

import os

from reviewer_bot.config import Settings, apply_proxy_environment


def test_proxy_environment_is_applied(monkeypatch) -> None:
    for key in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(key, raising=False)
    settings = Settings(
        _env_file=None,
        http_proxy="http://127.0.0.1:7890",
        https_proxy="http://127.0.0.1:7890",
        all_proxy="socks5://127.0.0.1:7890",
    )
    apply_proxy_environment(settings)
    assert os.environ["https_proxy"] == "http://127.0.0.1:7890"
    assert os.environ["HTTPS_PROXY"] == "http://127.0.0.1:7890"
    assert os.environ["all_proxy"] == "socks5://127.0.0.1:7890"


def test_discord_proxy_uses_http_proxy(monkeypatch) -> None:
    _clear_proxy_env(monkeypatch)
    settings = Settings(_env_file=None, https_proxy="http://127.0.0.1:7890")
    assert settings.discord_proxy == "http://127.0.0.1:7890"


def test_discord_proxy_ignores_socks_without_http_proxy(monkeypatch) -> None:
    _clear_proxy_env(monkeypatch)
    settings = Settings(_env_file=None, all_proxy="socks5://127.0.0.1:7890")
    assert settings.discord_proxy is None


def _clear_proxy_env(monkeypatch) -> None:
    for key in (
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
    ):
        monkeypatch.delenv(key, raising=False)
