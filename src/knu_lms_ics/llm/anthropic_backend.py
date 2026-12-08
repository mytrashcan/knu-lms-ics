"""Anthropic SDK 백엔드 — 네이티브 구조화 출력(messages.parse)을 그대로 쓴다."""

from __future__ import annotations

import logging

import anthropic
from pydantic import BaseModel, ValidationError

from .base import Completion, LLMClient, LLMError, Usage

log = logging.getLogger(__name__)

EFFORT_UNSUPPORTED_PREFIXES = ("claude-sonnet-4-5", "claude-haiku-4-5")


class AnthropicBackend(LLMClient):
    provider = "anthropic"

    def __init__(self, model: str, api_key: str, effort: str | None = None, base_url: str | None = None):
        if not api_key:
            raise LLMError("ANTHROPIC_API_KEY 가 없습니다")
        self.model = model
        self.effort = effort
        opts: dict = {"api_key": api_key}
        if base_url:
            opts["base_url"] = base_url
        self._client = anthropic.Anthropic(**opts)
        self.usage = Usage()

    def parse(self, *, system: str, user: str, schema: type[BaseModel], max_tokens: int = 16000) -> Completion:
        kwargs = {}
        if self.effort and not self.model.startswith(EFFORT_UNSUPPORTED_PREFIXES):
            kwargs["output_config"] = {"effort": self.effort}
        try:
            resp = self._client.messages.parse(
                model=self.model,
                max_tokens=max_tokens,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": user}],
                output_format=schema,
                **kwargs,
            )
        except ValidationError as e:
            raise LLMError(f"응답 스키마 검증 실패 ({e.error_count()}건)") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"API 오류 HTTP {e.status_code} ({type(e).__name__})") from e
        except anthropic.APIConnectionError as e:
            raise LLMError(f"API 연결 실패 ({type(e).__name__})") from e

        u = resp.usage
        usage = Usage(
            calls=1,
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read_tokens=u.cache_read_input_tokens or 0,
            cache_write_tokens=u.cache_creation_input_tokens or 0,
        )
        log.info("LLM 호출(%s/%s): 입력 %s, 출력 %s, 캐시 읽기 %s",
                 self.provider, self.model, u.input_tokens, u.output_tokens, u.cache_read_input_tokens)
        if resp.stop_reason != "end_turn":
            raise LLMError(f"stop_reason={resp.stop_reason}")
        if resp.parsed_output is None:
            raise LLMError("구조화 출력이 비어 있음")
        return Completion(parsed=resp.parsed_output, usage=usage, stop_reason=resp.stop_reason or "")
