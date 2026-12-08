"""LLM 백엔드 선택 팩토리.

`LLM_PROVIDER` 하나로 어떤 모델로 시험 일정을 추출할지 정한다. 새 백엔드를 붙이려면
`LLMClient` 를 구현하고 `build_backend()` 에 등록하면 끝 — 추출기·캐시 코드는 안 건드린다.

지원값:
  anthropic        ANTHROPIC_API_KEY (+ LLM_BASE_URL 로 게이트웨이 주소 변경 가능)
  commandcode      COMMANDCODE_API_KEY  (openai 호환)
  openrouter       OPENROUTER_API_KEY
  openai           OPENAI_API_KEY
  deepseek         DEEPSEEK_API_KEY
  qwen             DASHSCOPE_API_KEY    (QwenCloud = DashScope 국제판)
  custom           CUSTOM_LLM_BASE_URL + CUSTOM_LLM_API_KEY
  codex            Codex CLI 서브프로세스 (`codex exec -`)
  claude-cli       Claude Code CLI 서브프로세스 (`claude -p`)
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from .base import Completion, LLMClient, LLMError, Usage

log = logging.getLogger(__name__)

# provider -> (base_url, api_key_env, 기본 모델)
PRESETS: dict[str, tuple[str, str, str]] = {
    "anthropic": ("", "ANTHROPIC_API_KEY", "claude-sonnet-5-5"),
    "commandcode": ("https://api.commandcode.ai/provider/v1", "COMMANDCODE_API_KEY", "deepseek/deepseek-v4.1-flash"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "anthropic/claude-sonnet-4.5"),
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY", "gpt-5.5"),
    "deepseek": ("https://api.deepseek.com/v1", "DEEPSEEK_API_KEY", "deepseek-chat"),
    "qwen": ("https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "DASHSCOPE_API_KEY", "qwen3.7-max"),
    "custom": ("", "CUSTOM_LLM_API_KEY", ""),
}

CLI_COMMANDS: dict[str, tuple[list[str], str]] = {
    # Codex CLI: 프롬프트는 stdin, 결과는 stdout. -m 은 생략하고 사용자 config 를 무시한다.
    "codex": (["codex", "exec", "--ignore-user-config", "-"], "codex"),
    "claude-cli": (["claude", "-p"], "claude"),
}


def available_providers() -> list[str]:
    """현재 환경변수 기준으로 실제 호출 가능한 provider 목록."""
    out = []
    for name, (_, key_env, _) in PRESETS.items():
        if name == "custom":
            if os.environ.get("CUSTOM_LLM_BASE_URL") and os.environ.get(key_env):
                out.append(name)
            continue
        if name == "anthropic" or os.environ.get(key_env):
            out.append(name)
    out.extend(CLI_COMMANDS)
    return out


@dataclass
class BackendSpec:
    provider: str
    model: str


def build_backend(provider: str, model: str = "", effort: str | None = None) -> LLMClient:
    provider = (provider or "anthropic").strip().lower()
    if provider in CLI_COMMANDS:
        from .cli_backend import CLIBackend

        command, _ = CLI_COMMANDS[provider]
        return CLIBackend(command, model=model)
    if provider == "anthropic":
        from .anthropic_backend import AnthropicBackend

        return AnthropicBackend(
            model=model or PRESETS[provider][2],
            api_key=os.environ.get("ANTHROPIC_API_KEY", ""),
            effort=effort,
            base_url=os.environ.get("LLM_BASE_URL") or None,
        )
    if provider in PRESETS:
        from .openai_backend import OpenAICompatibleBackend

        base_url, key_env, default_model = PRESETS[provider]
        if provider == "custom":
            base_url = os.environ.get("CUSTOM_LLM_BASE_URL", "")
            if not base_url:
                raise LLMError("CUSTOM_LLM_BASE_URL 이 없습니다")
        return OpenAICompatibleBackend(
            model=model or default_model,
            api_key=os.environ.get(key_env, ""),
            base_url=os.environ.get(f"{provider.upper()}_LLM_BASE_URL") or base_url,
            provider_name=provider,
            json_schema=os.environ.get("LLM_JSON_SCHEMA", "1") != "0",
        )
    raise LLMError(f"알 수 없는 LLM_PROVIDER: {provider} (가능: {', '.join([*PRESETS, *CLI_COMMANDS])})")
