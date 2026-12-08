"""LLM 백엔드 공통 인터페이스.

추출기는 "이 스키마로 뽑아 줘"만 말하고, 실제 호출 방식(Anthropic SDK, OpenAI 호환
HTTP, Codex/Claude CLI)은 이 인터페이스 뒤에 숨는다. 백엔드를 바꿔도 추출기 코드는
그대로여야 한다 — provider 별 차이는 전부 각 구현 안에 있다.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass

from pydantic import BaseModel


class LLMError(RuntimeError):
    """호출 실패. 재시도 가치가 있는 실패와 없는 실패를 구분하지 않고 호출자가 판단한다."""


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def add(self, calls: int = 1, input_tokens: int = 0, output_tokens: int = 0,
            cache_read_tokens: int = 0, cache_write_tokens: int = 0) -> None:
        self.calls += calls
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.cache_read_tokens += cache_read_tokens
        self.cache_write_tokens += cache_write_tokens


@dataclass
class Completion:
    parsed: BaseModel | None
    usage: Usage
    stop_reason: str = ""
    raw_text: str = ""


class LLMClient(abc.ABC):
    """구조화 출력 하나를 돌려주는 최소 인터페이스."""

    provider: str = ""
    model: str = ""

    @abc.abstractmethod
    def parse(self, *, system: str, user: str, schema: type[BaseModel], max_tokens: int = 16000) -> Completion:
        """system/user 프롬프트로 schema 인스턴스를 얻는다. 실패하면 LLMError."""

    # -- 공용 헬퍼 -------------------------------------------------
    @staticmethod
    def coerce(text: str, schema: type[BaseModel]) -> BaseModel | None:
        """JSON 문자열(코드펜스·잡설 섞임 허용)을 schema 로 검증한다."""
        import json
        import re

        candidates = [text.strip()]
        fence = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
        if fence:
            candidates.insert(0, fence.group(1).strip())
        # 본문에서 첫 '{' ~ 마지막 '}' 구간도 시도한다(모델이 설명을 앞뒤에 붙이는 경우)
        first, last = text.find("{"), text.rfind("}")
        if 0 <= first < last:
            candidates.append(text[first:last + 1])
        for chunk in candidates:
            try:
                return schema.model_validate(json.loads(chunk))
            except (json.JSONDecodeError, ValueError):
                continue
        return None
