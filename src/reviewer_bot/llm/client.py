from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from reviewer_bot.llm.prompts import ITEM_EVALUATION_SYSTEM_PROMPT, REPORT_SYSTEM_PROMPT
from reviewer_bot.llm.schemas import (
    ItemEvaluationInput,
    ItemEvaluationOutput,
    ReportInput,
    ReportOutput,
)

logger = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class OpenAICompatibleLLMClient:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        temperature: float,
        max_output_tokens: int,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.temperature = temperature
        self.max_output_tokens = max_output_tokens
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            timeout=120,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def generate_review_report(self, report_input: ReportInput) -> ReportOutput:
        logger.info(
            "Sending review report request model=%s candidate_count=%s",
            self.model,
            len(report_input.candidates),
        )
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": self.max_output_tokens,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": REPORT_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": report_input.model_dump_json(),
                },
            ],
        }
        response = await self._client.post("/chat/completions", json=payload)
        if response.status_code >= 400:
            logger.warning("LLM review report request failed status=%s", response.status_code)
            raise LLMError(f"LLM API error {response.status_code}: {response.text}")
        data = response.json()
        content = _extract_content(data)
        try:
            parsed: dict[str, Any] = json.loads(content)
        except json.JSONDecodeError as exc:
            raise LLMError("LLM did not return valid JSON.") from exc
        logger.info("Received review report response model=%s", self.model)
        return ReportOutput.model_validate(parsed)

    async def evaluate_item(self, evaluation_input: ItemEvaluationInput) -> ItemEvaluationOutput:
        candidate = evaluation_input.candidate
        logger.info(
            "Sending item evaluation request model=%s item=%s#%s type=%s",
            self.model,
            candidate.repo,
            candidate.number,
            candidate.type,
        )
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "max_tokens": min(self.max_output_tokens, 1200),
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": ITEM_EVALUATION_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": evaluation_input.model_dump_json(),
                },
            ],
        }
        response = await self._client.post("/chat/completions", json=payload)
        if response.status_code >= 400:
            logger.warning(
                "LLM item evaluation request failed item=%s#%s status=%s",
                candidate.repo,
                candidate.number,
                response.status_code,
            )
            raise LLMError(f"LLM API error {response.status_code}: {response.text}")
        data = response.json()
        content = _extract_content(data)
        try:
            parsed: dict[str, Any] = json.loads(content)
        except json.JSONDecodeError as exc:
            raise LLMError("LLM did not return valid JSON.") from exc
        output = ItemEvaluationOutput.model_validate(parsed)
        logger.info(
            "Received item evaluation response item=%s#%s section=%s score=%s",
            candidate.repo,
            candidate.number,
            output.section,
            output.score,
        )
        return output


def _extract_content(data: dict[str, Any]) -> str:
    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError(f"Unexpected LLM response shape: {data}") from exc
