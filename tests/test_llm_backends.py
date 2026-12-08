"""백엔드 계약 — provider 를 바꿔도 추출기가 같은 경로를 타는지."""

import json

import httpx
import pytest

from knu_lms_ics.extract.exam import ExamExtraction, ExamItem
from knu_lms_ics.llm import PRESETS, available_providers, build_backend
from knu_lms_ics.llm.base import LLMClient, LLMError
from knu_lms_ics.llm.openai_backend import OpenAICompatibleBackend

SCHEMA = ExamExtraction


def exam_json() -> str:
    return json.dumps({
        "exams": [{
            "course": "운영체제", "exam_name": "중간고사", "date": "2026-10-28",
            "start_time": "15:00", "end_time": None, "location": "공학관 101호",
            "evidence": "중간고사는 10월 28일 15:00", "confidence": "high",
        }]
    }, ensure_ascii=False)


def test_coerce_handles_fenced_and_chatty_output():
    raw = f"설명입니다.\n```json\n{exam_json()}\n```\n끝."
    parsed = LLMClient.coerce(raw, SCHEMA)
    assert parsed is not None and parsed.exams[0].exam_name == "중간고사"
    assert LLMClient.coerce("not json", SCHEMA) is None


def test_unknown_provider_raises():
    with pytest.raises(LLMError):
        build_backend("nope")


def test_missing_key_raises():
    with pytest.raises(LLMError):
        build_backend("openrouter", "x/y")


def test_presets_cover_requested_providers():
    for name in ("anthropic", "commandcode", "openrouter", "openai", "deepseek", "qwen", "custom"):
        assert name in PRESETS


def test_cli_providers_registered():
    from knu_lms_ics.llm import CLI_COMMANDS

    assert set(CLI_COMMANDS) == {"codex", "claude-cli"}


def test_openai_backend_parses_json():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": exam_json()}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 7},
        })

    backend = OpenAICompatibleBackend("m", "k", "https://x/v1", provider_name="test",
                                      transport=httpx.MockTransport(handler))
    completion = backend.parse(system="s", user="u", schema=SCHEMA)
    assert completion.parsed is not None and completion.parsed.exams[0].location == "공학관 101호"
    assert completion.usage.input_tokens == 12 and completion.usage.output_tokens == 7
    assert seen["body"]["response_format"]["json_schema"]["strict"] is True


def test_openai_backend_falls_back_when_schema_unsupported():
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": "unsupported"})
        return httpx.Response(200, json={"choices": [{"message": {"content": exam_json()}}], "usage": {}})

    backend = OpenAICompatibleBackend("m", "k", "https://x/v1", provider_name="test",
                                      transport=httpx.MockTransport(handler))
    completion = backend.parse(system="s", user="u", schema=SCHEMA)
    assert completion.parsed is not None
    assert "response_format" in bodies[0] and "response_format" not in bodies[1]
    assert "JSON 스키마" in bodies[1]["messages"][0]["content"]


def test_openai_backend_http_error_is_llm_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad key"})

    backend = OpenAICompatibleBackend("m", "k", "https://x/v1", provider_name="test",
                                      transport=httpx.MockTransport(handler))
    with pytest.raises(LLMError) as exc:
        backend.parse(system="s", user="u", schema=SCHEMA)
    assert "401" in str(exc.value)


def test_available_providers_reads_env(monkeypatch):
    for key in ("ANTHROPIC_API_KEY", "COMMANDCODE_API_KEY", "OPENROUTER_API_KEY", "OPENAI_API_KEY",
                "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "CUSTOM_LLM_API_KEY", "CUSTOM_LLM_BASE_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    names = available_providers()
    assert "openrouter" in names and "openai" not in names
    assert "codex" in names and "claude-cli" in names
