from __future__ import annotations

import asyncio
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from sqlalchemy import select
from sqlalchemy.orm import Session

from reviewer_bot.db.models import OAuthState, User, utcnow
from reviewer_bot.github.client import GitHubOAuthClient


class OAuthStateError(RuntimeError):
    pass


@dataclass(frozen=True)
class OAuthResult:
    github_login: str
    github_id: str
    github_profile_url: str
    primary_email: str | None
    email_verified: bool


@dataclass(frozen=True)
class DeviceFlowStart:
    device_code: str
    user_code: str
    verification_uri: str
    expires_in: int
    interval: int


class GitHubOAuthService:
    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        callback_url: str,
        state_ttl_seconds: int,
        oauth_client: GitHubOAuthClient | None = None,
    ) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.callback_url = callback_url
        self.state_ttl_seconds = state_ttl_seconds
        self.oauth_client = oauth_client or GitHubOAuthClient(client_id, client_secret)

    def create_authorization_url(
        self,
        session: Session,
        *,
        discord_user_id: str,
        discord_display_name: str,
        guild_id: str | None,
        channel_id: str | None,
    ) -> str:
        state = secrets.token_urlsafe(32)
        now = utcnow()
        session.add(
            OAuthState(
                state=state,
                discord_user_id=discord_user_id,
                discord_display_name=discord_display_name,
                guild_id=guild_id,
                channel_id=channel_id,
                created_at=now,
                expires_at=now + timedelta(seconds=self.state_ttl_seconds),
            )
        )
        session.commit()
        query = urlencode(
            {
                "client_id": self.client_id,
                "redirect_uri": self.callback_url,
                "scope": "read:user user:email",
                "state": state,
            }
        )
        return f"https://github.com/login/oauth/authorize?{query}"

    def validate_state(self, session: Session, state: str) -> OAuthState:
        record = session.get(OAuthState, state)
        now = utcnow()
        if record is None:
            raise OAuthStateError("Invalid OAuth state.")
        if record.used_at is not None:
            raise OAuthStateError("OAuth state has already been used.")
        if _as_aware(record.expires_at) < now:
            raise OAuthStateError("OAuth state has expired.")
        record.used_at = now
        session.add(record)
        session.flush()
        return record

    async def complete_callback(self, session: Session, *, code: str, state: str) -> OAuthResult:
        state_record = self.validate_state(session, state)
        token = await self.oauth_client.exchange_code(code)
        return await self._store_user_from_token(session, state_record=state_record, token=token)

    async def start_device_flow(
        self,
        session: Session,
        *,
        discord_user_id: str,
        discord_display_name: str,
        guild_id: str | None,
        channel_id: str | None,
    ) -> DeviceFlowStart:
        payload = await self.oauth_client.request_device_code()
        now = utcnow()
        expires_in = int(payload.get("expires_in", 900))
        interval = int(payload.get("interval", 5))
        session.add(
            OAuthState(
                state=payload["device_code"],
                discord_user_id=discord_user_id,
                discord_display_name=discord_display_name,
                guild_id=guild_id,
                channel_id=channel_id,
                created_at=now,
                expires_at=now + timedelta(seconds=expires_in),
            )
        )
        session.commit()
        return DeviceFlowStart(
            device_code=payload["device_code"],
            user_code=payload["user_code"],
            verification_uri=payload["verification_uri"],
            expires_in=expires_in,
            interval=interval,
        )

    async def wait_for_device_flow(
        self,
        session: Session,
        *,
        device_code: str,
        interval: int,
    ) -> OAuthResult:
        while True:
            state_record = session.get(OAuthState, device_code)
            if state_record is None:
                raise OAuthStateError("Invalid OAuth device code.")
            if state_record.used_at is not None:
                raise OAuthStateError("OAuth device code has already been used.")
            if _as_aware(state_record.expires_at) < utcnow():
                raise OAuthStateError("OAuth device code has expired.")

            payload = await self.oauth_client.poll_device_token(device_code=device_code)
            error = payload.get("error")
            if not error:
                token = payload.get("access_token")
                if not token:
                    raise OAuthStateError(f"Device flow did not return access_token: {payload}")
                state_record.used_at = utcnow()
                session.add(state_record)
                session.flush()
                return await self._store_user_from_token(
                    session,
                    state_record=state_record,
                    token=token,
                )
            if error == "authorization_pending":
                await asyncio.sleep(interval)
                continue
            if error == "slow_down":
                interval += 5
                await asyncio.sleep(interval)
                continue
            if error == "expired_token":
                raise OAuthStateError("GitHub device code expired.")
            if error == "access_denied":
                raise OAuthStateError("GitHub authorization was denied.")
            raise OAuthStateError(f"GitHub device flow failed: {error}")

    async def _store_user_from_token(
        self,
        session: Session,
        *,
        state_record: OAuthState,
        token: str,
    ) -> OAuthResult:
        user_payload = await self.oauth_client.fetch_user(token)
        emails_payload = await self.oauth_client.fetch_emails(token)
        primary_email = _pick_primary_email(emails_payload)
        verified = _is_primary_email_verified(emails_payload, primary_email)

        github_login = user_payload["login"]
        github_id = str(user_payload["id"])
        profile_url = user_payload.get("html_url") or f"https://github.com/{github_login}"

        existing = session.scalar(
            select(User).where(User.discord_user_id == state_record.discord_user_id)
        )
        now = utcnow()
        if existing is None:
            existing = User(
                discord_user_id=state_record.discord_user_id,
                created_at=now,
                verified_at=now,
                github_login=github_login,
            )
        existing.discord_display_name = state_record.discord_display_name
        existing.github_id = github_id
        existing.github_login = github_login
        existing.github_profile_url = profile_url
        existing.github_primary_email = primary_email
        existing.github_email_verified = verified
        existing.verified_at = now
        existing.updated_at = now
        session.add(existing)
        session.commit()

        return OAuthResult(
            github_login=github_login,
            github_id=github_id,
            github_profile_url=profile_url,
            primary_email=primary_email,
            email_verified=verified,
        )


def _pick_primary_email(emails: list[dict]) -> str | None:
    for email in emails:
        if email.get("primary"):
            return email.get("email")
    return emails[0].get("email") if emails else None


def _is_primary_email_verified(emails: list[dict], primary_email: str | None) -> bool:
    if not primary_email:
        return False
    for email in emails:
        if email.get("email") == primary_email:
            return bool(email.get("verified"))
    return False


def _as_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value
