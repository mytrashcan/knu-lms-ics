"""OpenAI 호환 백엔드 — CommandCode/OpenRouter/QwenCloud/DeepSeek 등 같은 프로토콜.

구조화 출력은 `response_format={"type":"json_schema"}` 를 지원하는 서버면 그대로 쓰고,
아니면 프롬프트로 스키마를 지시한 뒤 응답 JSON을 검증한다(서버마다 지원 수준이 다름).
"""

from __future__ import annotations

import json
import logging

import httpx
from pydantic import BaseModel

from .base import Completion, LLMClient, LLMError, Usage

log = logging.getLogger(__name__)

TIMEOUT_SEC = 180


class OpenAICompatibleBackend(LLMClient):
    provider = "openai-compatible"

    def __init__(
        self,
        model: str,
        api_key: str,
        base_url: str,
        provider_name: str = "openai-compatible",
        json_schema: bool = True,
        extra_headers: dict[str, str] | None = None,
        timeout: float = TIMEOUT_SEC,
        transport=None,
    ):
        if not api_key:
            raise LLMError(f"{provider_name}: API 키가 없습니다")
        self.provider = provider_name
        self.model = model
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json",
                         **(extra_headers or {})}
        self._json_schema = json_schema
        self._timeout = timeout
        self._transport = transport  # 테스트용 httpx.MockTransport 주입점

    def _schema_instruction(self, schema: type[BaseModel]) -> str:
        return (
            "\n\n반드시 아래 JSON 스키마에 맞는 JSON 객체 하나만 출력해라. "
            "설명·마크다운·코드펜스를 붙이지 마라.\n"
            + json.dumps(schema.model_json_schema(), ensure_ascii=False)
        )

    def parse(self, *, system: str, user: str, schema: type[BaseModel], max_tokens: int = 16000) -> Completion:
        payload: dict = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system if self._json_schema else system + self._schema_instruction(schema)},
                {"role": "user", "content": user},
            ],
        }
        if self._json_schema:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": schema.__name__,
                    "schema": schema.model_json_schema(),
                    "strict": True,
                },
            }

        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
                resp = client.post(self._url, headers=self._headers, json=payload)
        except httpx.HTTPError as e:
            raise LLMError(f"API 연결 실패 ({type(e).__name__})") from e

        if resp.status_code >= 400:
            # json_schema 미지원 서버는 400을 돌려준다 — 이 경우 한 번만 프롬프트 지시로 재시도한다.
            if self._json_schema and resp.status_code in (400, 422):
                log.warning("%s: json_schema 미지원으로 보임(HTTP %s) — 프롬프트 지시로 재시도",
                            self.provider, resp.status_code)
                self._json_schema = False
                return self.parse(system=system, user=user, schema=schema, max_tokens=max_tokens)
            raise LLMError(f"API 오류 HTTP {resp.status_code}: {resp.text[:200]}")

        try:
            body = resp.json()
        except ValueError as e:
            raise LLMError("응답이 JSON이 아님") from e
        choices = body.get("choices") or []
        if not choices:
            raise LLMError(f"응답에 choices 없음: {str(body)[:200]}")
        choice = choices[0]
        text = (choice.get("message") or {}).get("content") or ""
        parsed = self.coerce(text, schema)
        usage = Usage(
            calls=1,
            input_tokens=int((body.get("usage") or {}).get("prompt_tokens") or 0),
            output_tokens=int((body.get("usage") or {}).get("completion_tokens") or 0),
        )
        log.info("LLM 호출(%s/%s): 입력 %s, 출력 %s", self.provider, self.model,
                 usage.input_tokens, usage.output_tokens)
        if parsed is None:
            raise LLMError(f"스키마 검증 실패 — 응답 앞부분: {text[:200]!r}")
        return Completion(parsed=parsed, usage=usage, stop_reason=choice.get("finish_reason") or "", raw_text=text)
