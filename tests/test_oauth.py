from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from reviewer_bot.db.models import OAuthState, User, utcnow
from reviewer_bot.github.oauth import GitHubOAuthService, OAuthStateError


class FakeOAuthClient:
    def __init__(self) -> None:
        self.poll_count = 0

    async def exchange_code(self, code: str) -> str:
        assert code == "code"
        return "token"

    async def request_device_code(self, *, scope: str = "read:user user:email") -> dict:
        assert scope == "read:user user:email"
        return {
            "device_code": "device-code",
            "user_code": "ABCD-EFGH",
            "verification_uri": "https://github.com/login/device",
            "expires_in": 900,
            "interval": 0,
        }

    async def poll_device_token(self, *, device_code: str) -> dict:
        assert device_code == "device-code"
        self.poll_count += 1
        if self.poll_count == 1:
            return {"error": "authorization_pending"}
        return {"access_token": "token"}

    async def fetch_user(self, access_token: str) -> dict:
        assert access_token == "token"
        return {"id": 42, "login": "octocat", "html_url": "https://github.com/octocat"}

    async def fetch_emails(self, access_token: str) -> list[dict]:
        assert access_token == "token"
        return [{"email": "octocat@example.com", "primary": True, "verified": True}]


def make_service() -> GitHubOAuthService:
    return GitHubOAuthService(
        client_id="cid",
        client_secret="secret",
        callback_url="http://localhost/callback",
        state_ttl_seconds=600,
        oauth_client=FakeOAuthClient(),  # type: ignore[arg-type]
    )


async def test_oauth_callback_stores_verified_identity(session: Session) -> None:
    service = make_service()
    url = service.create_authorization_url(
        session,
        discord_user_id="123",
        discord_display_name="Alice",
        guild_id="1",
        channel_id="2",
    )
    state = url.split("state=")[1]
    result = await service.complete_callback(session, code="code", state=state)
    assert result.github_login == "octocat"
    user = session.scalar(select(User).where(User.discord_user_id == "123"))
    assert user is not None
    assert user.github_login == "octocat"
    assert user.github_primary_email == "octocat@example.com"
    assert not hasattr(user, "github_oauth_token")


def test_oauth_state_expires(session: Session) -> None:
    state = OAuthState(
        state="expired",
        discord_user_id="123",
        expires_at=utcnow() - timedelta(seconds=1),
    )
    session.add(state)
    session.commit()
    with pytest.raises(OAuthStateError):
        make_service().validate_state(session, "expired")


def test_oauth_state_is_one_time_use(session: Session) -> None:
    service = make_service()
    url = service.create_authorization_url(
        session,
        discord_user_id="123",
        discord_display_name="Alice",
        guild_id=None,
        channel_id=None,
    )
    state = url.split("state=")[1]
    service.validate_state(session, state)
    session.commit()
    with pytest.raises(OAuthStateError):
        service.validate_state(session, state)


async def test_device_flow_stores_verified_identity_without_callback(session: Session) -> None:
    service = make_service()
    device = await service.start_device_flow(
        session,
        discord_user_id="123",
        discord_display_name="Alice",
        guild_id="1",
        channel_id="2",
    )
    assert device.user_code == "ABCD-EFGH"
    result = await service.wait_for_device_flow(
        session,
        device_code=device.device_code,
        interval=device.interval,
    )
    assert result.github_login == "octocat"
    user = session.scalar(select(User).where(User.discord_user_id == "123"))
    assert user is not None
    assert user.github_login == "octocat"
    assert not hasattr(user, "github_oauth_token")
