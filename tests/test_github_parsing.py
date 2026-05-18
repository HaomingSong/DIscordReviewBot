from __future__ import annotations

import pytest

from reviewer_bot.github.parsing import ItemParseError, extract_item_refs, parse_item_ref


def test_parse_github_issue_url() -> None:
    ref = parse_item_ref("https://github.com/huggingface/lerobot/issues/123")
    assert ref.repo_full_name == "huggingface/lerobot"
    assert ref.number == 123
    assert ref.item_type == "issue"


def test_parse_github_pr_url() -> None:
    ref = parse_item_ref("https://github.com/huggingface/lerobot/pull/456")
    assert ref.repo_full_name == "huggingface/lerobot"
    assert ref.number == 456
    assert ref.item_type == "pr"


def test_parse_bare_number_with_repo() -> None:
    ref = parse_item_ref("#789", repo="huggingface/lerobot")
    assert ref.repo_full_name == "huggingface/lerobot"
    assert ref.number == 789
    assert ref.item_type is None


def test_parse_unsupported_ref() -> None:
    with pytest.raises(ItemParseError):
        parse_item_ref("not an issue")


def test_extract_item_refs_from_message() -> None:
    refs = extract_item_refs("I'll take PR #12 and https://github.com/o/r/issues/9")
    assert {ref.number for ref in refs} == {12, 9}
