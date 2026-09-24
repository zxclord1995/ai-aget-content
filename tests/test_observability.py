"""
Тесты agents/observability.py — трекинг LLM-вызовов (см. docstring модуля).

Проверяется: (1) NoopLlmCallTracer по умолчанию (без env) ничего не пишет и не
падает; (2) JsonlLlmCallTracer реально пишет одну строку с латентностью,
токенами и меткой блока/агента на успешный вызов; (3) исключение внутри
`with trace_llm_call(...)` не гасится и попадает в запись как ok=False/error.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents import observability as obs  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_tracer_singleton(monkeypatch):
    monkeypatch.delenv("LOGFIRE_TOKEN", raising=False)
    monkeypatch.delenv("LLM_TRACE_LOG_DIR", raising=False)
    obs.reset_tracer_for_tests()
    yield
    obs.reset_tracer_for_tests()


def test_default_tracer_is_noop_without_env():
    assert isinstance(obs.default_tracer(), obs.NoopLlmCallTracer)


def test_trace_llm_call_success_records_tokens_and_latency(tmp_path):
    tracer = obs.JsonlLlmCallTracer(tmp_path / "llm_calls.jsonl")

    with obs.trace_llm_call(
        block="block_c", agent="passage_writer_agent", provider="openrouter",
        model="google/gemini-3.8-flash", system_prompt="sys", user_content="user",
        attempt=0, tracer=tracer,
    ) as outcome:
        outcome.ok = True
        outcome.response_text = "готовый пассаж"
        outcome.prompt_tokens = 120
        outcome.completion_tokens = 340

    lines = (tmp_path / "llm_calls.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["block"] == "block_c"
    assert row["agent"] == "passage_writer_agent"
    assert row["provider"] == "openrouter"
    assert row["ok"] is True
    assert row["prompt_tokens"] == 120
    assert row["completion_tokens"] == 340
    assert row["latency_s"] >= 0
    assert row["response_text"] == "готовый пассаж"


def test_trace_llm_call_propagates_exception_and_records_error(tmp_path):
    tracer = obs.JsonlLlmCallTracer(tmp_path / "llm_calls.jsonl")

    with pytest.raises(ValueError, match="boom"):
        with obs.trace_llm_call(
            block="block_d", agent="triplet_generator_agent", provider="anthropic",
            model="claude-opus-5", system_prompt="sys", user_content="user",
            attempt=1, tracer=tracer,
        ):
            raise ValueError("boom")

    row = json.loads((tmp_path / "llm_calls.jsonl").read_text(encoding="utf-8").strip())
    assert row["ok"] is False
    assert "boom" in row["error"]
    assert row["attempt"] == 1


def test_jsonl_tracer_trims_long_text(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_TRACE_MAX_CHARS", "10")
    tracer = obs.JsonlLlmCallTracer(tmp_path / "llm_calls.jsonl")

    with obs.trace_llm_call(
        block="block_c", agent="lead_writer_agent", provider="openrouter", model="m",
        system_prompt="x" * 100, user_content="y" * 100, tracer=tracer,
    ) as outcome:
        outcome.ok = True

    row = json.loads((tmp_path / "llm_calls.jsonl").read_text(encoding="utf-8").strip())
    assert row["system_prompt"].endswith("…[truncated]")
    assert len(row["system_prompt"]) < 100


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
