from __future__ import annotations

import re
from dataclasses import dataclass

from reviewer_bot.github.parsing import ParsedItemRef, extract_item_refs

CLAIM_PATTERNS = [
    re.compile(r"(我来|我可以|我会|负责|认领).{0,16}(处理|review|审|看|负责)", re.IGNORECASE),
    re.compile(r"(处理|review|审|看|负责).{0,16}(我来|我可以|我会|认领)", re.IGNORECASE),
    re.compile(r"\b(i'll|i will|i can|let me)\s+(take|review|handle|work on)\b", re.IGNORECASE),
    re.compile(r"\b(reviewing|taking|working on|i'm on)\b", re.IGNORECASE),
]


@dataclass(frozen=True)
class SoftClaimDetection:
    refs: list[ParsedItemRef]
    confidence: str


def detect_soft_claim(content: str) -> SoftClaimDetection | None:
    refs = extract_item_refs(content)
    if not refs:
        return None
    if any(pattern.search(content) for pattern in CLAIM_PATTERNS):
        return SoftClaimDetection(refs=refs, confidence="high")
    return None
