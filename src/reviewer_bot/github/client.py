from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx


class GitHubError(RuntimeError):
    pass


class GitHubNotFound(GitHubError):
    pass


class GitHubPermissionError(GitHubError):
    pass


class GitHubRateLimitError(GitHubPermissionError):
    def __init__(self, message: str, *, reset_epoch: int | None = None) -> None:
        super().__init__(message)
        self.reset_epoch = reset_epoch


def _parse_github_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@dataclass(frozen=True)
class GitHubItemDTO:
    repo_full_name: str
    number: int
    type: str
    url: str
    title: str
    body_excerpt: str
    state: str
    is_draft: bool
    merged_at: datetime | None
    closed_at: datetime | None
    labels: list[str]
    assignees: list[str]
    author_login: str
    github_node_id: str
    created_at_github: datetime | None
    updated_at_github: datetime | None


class GitHubClient:
    def __init__(
        self,
        token: str,
        *,
        base_url: str = "https://api.github.com",
        request_interval_seconds: float = 0,
    ) -> None:
        self.token = token
        self.base_url = base_url.rstrip("/")
        self.request_interval_seconds = request_interval_seconds
        self._rate_lock = asyncio.Lock()
        self._last_request_at = 0.0
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                **({"Authorization": f"Bearer {token}"} if token else {}),
            },
            timeout=30,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        await self._wait_for_rate_slot()
        response = await self._client.request(method, url, **kwargs)
        if response.status_code == 404:
            raise GitHubNotFound(url)
        if _is_rate_limited(response):
            reset_header = response.headers.get("x-ratelimit-reset")
            reset_epoch = int(reset_header) if reset_header and reset_header.isdigit() else None
            raise GitHubRateLimitError(response.text, reset_epoch=reset_epoch)
        if response.status_code in {401, 403}:
            raise GitHubPermissionError(response.text)
        if response.status_code >= 400:
            raise GitHubError(f"GitHub API error {response.status_code}: {response.text}")
        if not response.content:
            return None
        return response.json()

    async def _wait_for_rate_slot(self) -> None:
        if self.request_interval_seconds <= 0:
            return
        async with self._rate_lock:
            now = time.monotonic()
            wait_seconds = self.request_interval_seconds - (now - self._last_request_at)
            if wait_seconds > 0:
                await asyncio.sleep(wait_seconds)
            self._last_request_at = time.monotonic()

    async def fetch_issue(self, repo_full_name: str, number: int) -> dict[str, Any]:
        return await self._request("GET", f"/repos/{repo_full_name}/issues/{number}")

    async def fetch_pull_request(self, repo_full_name: str, number: int) -> dict[str, Any]:
        return await self._request("GET", f"/repos/{repo_full_name}/pulls/{number}")

    async def fetch_item(
        self, repo_full_name: str, number: int, item_type: str | None = None
    ) -> GitHubItemDTO:
        issue = await self.fetch_issue(repo_full_name, number)
        inferred_type = "pr" if "pull_request" in issue else "issue"
        if item_type and item_type != inferred_type:
            raise GitHubNotFound(f"{repo_full_name}#{number} is not a {item_type}")

        pr_payload: dict[str, Any] | None = None
        if inferred_type == "pr":
            pr_payload = await self.fetch_pull_request(repo_full_name, number)

        return self._to_item_dto(repo_full_name, issue, pr_payload)

    async def list_open_items_page(
        self, repo_full_name: str, *, page: int, per_page: int = 100
    ) -> list[GitHubItemDTO]:
        payload = await self._request(
            "GET",
            f"/repos/{repo_full_name}/issues",
            params={
                "state": "open",
                "per_page": per_page,
                "page": page,
                "sort": "updated",
                "direction": "desc",
            },
        )
        return [self._to_item_dto(repo_full_name, item, None) for item in payload]

    async def check_assignable(self, repo_full_name: str, login: str) -> bool:
        try:
            await self._request("GET", f"/repos/{repo_full_name}/assignees/{login}")
        except GitHubNotFound:
            return False
        return True

    async def add_assignee(self, repo_full_name: str, number: int, login: str) -> None:
        await self._request(
            "POST",
            f"/repos/{repo_full_name}/issues/{number}/assignees",
            json={"assignees": [login]},
        )

    async def search_items(self, query: str, *, per_page: int = 50) -> list[dict[str, Any]]:
        payload = await self._request(
            "GET", "/search/issues", params={"q": query, "per_page": per_page}
        )
        return list(payload.get("items", []))

    async def search_count(self, query: str) -> int:
        payload = await self._request("GET", "/search/issues", params={"q": query, "per_page": 1})
        return int(payload.get("total_count") or 0)

    async def fetch_comments(
        self, repo_full_name: str, number: int, *, per_page: int = 20
    ) -> list[Any]:
        return await self._request(
            "GET",
            f"/repos/{repo_full_name}/issues/{number}/comments",
            params={"per_page": per_page},
        )

    @staticmethod
    def _to_item_dto(
        repo_full_name: str, issue: dict[str, Any], pr_payload: dict[str, Any] | None
    ) -> GitHubItemDTO:
        item_type = "pr" if pr_payload is not None or "pull_request" in issue else "issue"
        body = issue.get("body") or ""
        assignees = [assignee["login"] for assignee in issue.get("assignees") or []]
        labels = [
            label["name"] if isinstance(label, dict) else str(label)
            for label in issue.get("labels") or []
        ]
        return GitHubItemDTO(
            repo_full_name=repo_full_name,
            number=int(issue["number"]),
            type=item_type,
            url=issue.get("html_url") or "",
            title=issue.get("title") or "",
            body_excerpt=body[:2000],
            state=issue.get("state") or "",
            is_draft=bool(pr_payload.get("draft")) if pr_payload else False,
            merged_at=_parse_github_dt(pr_payload.get("merged_at")) if pr_payload else None,
            closed_at=_parse_github_dt(issue.get("closed_at")),
            labels=labels,
            assignees=assignees,
            author_login=(issue.get("user") or {}).get("login") or "",
            github_node_id=issue.get("node_id") or "",
            created_at_github=_parse_github_dt(issue.get("created_at")),
            updated_at_github=_parse_github_dt(issue.get("updated_at")),
        )


def _is_rate_limited(response: httpx.Response) -> bool:
    if response.status_code == 429:
        return True
    if response.status_code != 403:
        return False
    if response.headers.get("x-ratelimit-remaining") == "0":
        return True
    return "rate limit" in response.text.lower()


class GitHubOAuthClient:
    def __init__(self, client_id: str, client_secret: str) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self._client = httpx.AsyncClient(timeout=30)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def exchange_code(self, code: str) -> str:
        response = await self._client.post(
            "https://github.com/login/oauth/access_token",
            headers={"Accept": "application/json"},
            data={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "code": code,
            },
        )
        response.raise_for_status()
        payload = response.json()
        token = payload.get("access_token")
        if not token:
            raise GitHubError(f"OAuth exchange did not return access_token: {payload}")
        return token

    async def request_device_code(self, *, scope: str = "read:user user:email") -> dict[str, Any]:
        response = await self._client.post(
            "https://github.com/login/device/code",
            headers={"Accept": "application/json"},
            data={
                "client_id": self.client_id,
                "scope": scope,
            },
        )
        response.raise_for_status()
        payload = response.json()
        if "device_code" not in payload or "user_code" not in payload:
            raise GitHubError(f"Device flow did not return codes: {payload}")
        return payload

    async def poll_device_token(self, *, device_code: str) -> dict[str, Any]:
        response = await self._client.post(
            "https://github.com/login/oauth/access_token",
            headers={"Accept": "application/json"},
            data={
                "client_id": self.client_id,
                "device_code": device_code,
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            },
        )
        response.raise_for_status()
        return response.json()

    async def fetch_user(self, access_token: str) -> dict[str, Any]:
        response = await self._client.get(
            "https://api.github.com/user",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {access_token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        response.raise_for_status()
        return response.json()

    async def fetch_emails(self, access_token: str) -> list[dict[str, Any]]:
        response = await self._client.get(
            "https://api.github.com/user/emails",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {access_token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        response.raise_for_status()
        return list(response.json())
