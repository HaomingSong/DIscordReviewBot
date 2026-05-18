from __future__ import annotations

import re
from dataclasses import dataclass

GITHUB_ITEM_URL_RE = re.compile(
    r"https?://github\.com/(?P<owner>[^/\s]+)/(?P<repo>[^/\s]+)/(?:issues|pull)/(?P<number>\d+)",
    re.IGNORECASE,
)
GITHUB_ITEM_URL_TYPED_RE = re.compile(
    r"https?://github\.com/(?P<owner>[^/\s]+)/(?P<repo>[^/\s]+)/(?P<kind>issues|pull)/(?P<number>\d+)",
    re.IGNORECASE,
)
BARE_REF_RE = re.compile(r"^(?:GH)?#?(?P<number>\d+)$", re.IGNORECASE)


@dataclass(frozen=True)
class ParsedItemRef:
    repo_full_name: str | None
    number: int
    item_type: str | None


class ItemParseError(ValueError):
    pass


def parse_item_ref(value: str, repo: str | None = None) -> ParsedItemRef:
    cleaned = value.strip()
    typed_match = GITHUB_ITEM_URL_TYPED_RE.search(cleaned)
    if typed_match:
        owner = typed_match.group("owner")
        repo_name = typed_match.group("repo")
        kind = typed_match.group("kind").lower()
        return ParsedItemRef(
            repo_full_name=f"{owner}/{repo_name}",
            number=int(typed_match.group("number")),
            item_type="pr" if kind == "pull" else "issue",
        )

    bare_match = BARE_REF_RE.match(cleaned)
    if bare_match:
        return ParsedItemRef(
            repo_full_name=repo,
            number=int(bare_match.group("number")),
            item_type=None,
        )

    raise ItemParseError(f"Unsupported GitHub item reference: {value}")


def extract_item_refs(content: str) -> list[ParsedItemRef]:
    refs: list[ParsedItemRef] = []
    for match in GITHUB_ITEM_URL_TYPED_RE.finditer(content):
        kind = match.group("kind").lower()
        refs.append(
            ParsedItemRef(
                repo_full_name=f"{match.group('owner')}/{match.group('repo')}",
                number=int(match.group("number")),
                item_type="pr" if kind == "pull" else "issue",
            )
        )
    for match in re.finditer(r"(?:(?:PR|issue|GH)\s*)?#(?P<number>\d+)\b", content, re.IGNORECASE):
        refs.append(
            ParsedItemRef(
                repo_full_name=None,
                number=int(match.group("number")),
                item_type=None,
            )
        )
    return refs
