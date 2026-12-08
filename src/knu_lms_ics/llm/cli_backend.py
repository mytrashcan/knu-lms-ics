"""CLI 백엔드 — Codex / Claude Code 를 서브프로세스로 호출한다.

쿠키·구독 로그인만 있어 API 키가 없을 때 쓰는 경로. CLI 특성상 느리고 출력이
자유 형식이므로, 스키마는 프롬프트로 지시하고 응답 JSON을 검증한다.
"""

from __future__ import annotations

import json
import logging
import subprocess

from pydantic import BaseModel

from .base import Completion, LLMClient, LLMError, Usage

log = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SEC = 600


class CLIBackend(LLMClient):
    provider = "cli"

    def __init__(self, command: list[str], model: str = "", timeout: float = DEFAULT_TIMEOUT_SEC):
        self._command = list(command)
        self.model = model or "cli"
        self._timeout = timeout
        if not self._command:
            raise LLMError("CLI 명령이 비어 있습니다")

    def _prompt(self, system: str, user: str, schema: type[BaseModel]) -> str:
        return (
            f"{system}\n\n{user}\n\n"
            "반드시 아래 JSON 스키마에 맞는 JSON 객체 하나만 출력해라. "
            "설명·마크다운·코드펜스를 붙이지 마라.\n"
            + json.dumps(schema.model_json_schema(), ensure_ascii=False)
        )

    def parse(self, *, system: str, user: str, schema: type[BaseModel], max_tokens: int = 16000) -> Completion:
        prompt = self._prompt(system, user, schema)
        try:
            proc = subprocess.run(
                self._command, input=prompt, capture_output=True, text=True, timeout=self._timeout, check=False,
            )
        except (OSError, subprocess.SubprocessError) as e:
            raise LLMError(f"CLI 실행 실패 ({type(e).__name__})") from e
        if proc.returncode != 0:
            raise LLMError(f"CLI 종료 코드 {proc.returncode}: {proc.stderr[-200:]}")
        parsed = self.coerce(proc.stdout, schema)
        if parsed is None:
            raise LLMError(f"스키마 검증 실패 — 출력 앞부분: {proc.stdout[:200]!r}")
        log.info("LLM 호출(%s/%s): CLI 완료", self.provider, self.model)
        return Completion(parsed=parsed, usage=Usage(calls=1), stop_reason="stop", raw_text=proc.stdout)
