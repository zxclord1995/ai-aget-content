"""
Тесты agents/model_transport.py: классификация fatal/retryable и раннер
цепочки моделей run_with_fallback.

Запуск: cd "AI agent content" && python3 -m pytest tests/test_model_transport.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents import model_transport as mt


@pytest.mark.parametrize(
    "msg",
    [
        "401 Invalid API key provided",
        "authentication_error: could not resolve authentication",
        "Your credit balance is too low to run this request",
        "You exceeded your current quota",
        "This account has been disabled",
        "usage limit reached for claude-opus-5",
        "Ignoring 3 permissions.allow entries from .claude/settings.json: "
        "this workspace has not been trusted. Run Claude Code interactively "
        "here once and accept the trust dialog, or set "
        'projects["/repo"].hasTrustDialogAccepted: true in ~/.claude.json.',
    ],
)
def test_is_fatal_message_true(msg):
    assert mt.is_fatal_message(msg) is True


@pytest.mark.parametrize(
    "msg",
    [
        "",
        None,
        "429 rate limit exceeded",
        "upstream overloaded, try again",
        "gateway timeout",
        "No endpoints found for google/gemini-3-pro-preview",
        "read timed out",
    ],
)
def test_is_fatal_message_false(msg):
    assert mt.is_fatal_message(msg) is False


def test_retryable_hint_beats_fatal_substring():
    # рядом и "quota", и "rate limit" -> считаем повторяемым
    assert mt.is_fatal_message("rate limit hit near your quota window") is False


@pytest.mark.parametrize("status,expected", [(401, False), (402, False), (403, False),
                                             (429, True), (500, True), (503, True),
                                             (400, False), (404, False), (422, False)])
def test_http_status_retryable(status, expected):
    assert mt.http_status_retryable(status) is expected


def test_model_chain_dedupes_preserving_order():
    assert mt.model_chain("a", ["b", "a", "c", "b"]) == ["a", "b", "c"]
    assert mt.model_chain("a", None) == ["a"]


def test_run_with_fallback_returns_first_success():
    calls: list[tuple[str, int]] = []

    def attempt(model, i):
        calls.append((model, i))
        return f"ok:{model}"

    assert mt.run_with_fallback(models=["m1", "m2"], attempt_fn=attempt, per_model_retries=2) == "ok:m1"
    assert calls == [("m1", 0)]


def test_run_with_fallback_retries_then_next_model():
    calls: list[tuple[str, int]] = []

    def attempt(model, i):
        calls.append((model, i))
        if model == "m1":
            raise mt.TransportError("overloaded", retryable=True)
        return "ok:m2"

    assert mt.run_with_fallback(models=["m1", "m2"], attempt_fn=attempt, per_model_retries=2) == "ok:m2"
    # m1: попытки 0,1,2 -> затем m2 попытка 0
    assert calls == [("m1", 0), ("m1", 1), ("m1", 2), ("m2", 0)]


def test_run_with_fallback_fatal_stops_immediately():
    calls: list[str] = []

    def attempt(model, i):
        calls.append(model)
        raise mt.TransportError("401 Invalid API key", retryable=False)

    with pytest.raises(mt.TransportError):
        mt.run_with_fallback(models=["m1", "m2"], attempt_fn=attempt, per_model_retries=3)
    assert calls == ["m1"]  # ни ретраев, ни второй модели


def test_run_with_fallback_raises_last_when_chain_exhausted():
    def attempt(model, i):
        raise mt.TransportError(f"fail {model}", retryable=True)

    with pytest.raises(mt.TransportError) as ei:
        mt.run_with_fallback(models=["m1", "m2"], attempt_fn=attempt, per_model_retries=0)
    assert ei.value.model == "m2"


def test_headless_resolve_chain_default_and_overrides(monkeypatch):
    from agents import headless_claude as hc

    monkeypatch.delenv("LLM_FALLBACK_DISABLE", raising=False)
    assert hc._resolve_chain("claude-opus-5", None) == ["claude-opus-5", "claude-sonnet-5"]
    assert hc._resolve_chain("claude-opus-5", []) == ["claude-opus-5"]
    assert hc._resolve_chain("claude-opus-5", ["x"]) == ["claude-opus-5", "x"]
    monkeypatch.setenv("LLM_FALLBACK_DISABLE", "1")
    assert hc._resolve_chain("claude-opus-5", None) == ["claude-opus-5"]


# ---------------------------------------------------------------------------
# strip_json_fence — обмен данными между блоками пайплайна (Block A/B/C ->
# json.loads(content) в openrouter_client.py / classifier_agent.py /
# outline_builder_agent.py / skeleton_builder_agent.py): response_format=
# json_schema strict почти всегда даёт "голый" JSON, но не 100% моделей
# фолбэк-цепочки следуют этому одинаково строго.
# ---------------------------------------------------------------------------


def test_strip_json_fence_passes_through_bare_json():
    assert mt.strip_json_fence('{"a": 1}') == '{"a": 1}'


def test_strip_json_fence_strips_json_labeled_fence():
    text = '```json\n{"a": 1, "b": [1, 2]}\n```'
    assert mt.strip_json_fence(text) == '{"a": 1, "b": [1, 2]}'


def test_strip_json_fence_strips_bare_fence_without_language_tag():
    text = '```\n{"a": 1}\n```'
    assert mt.strip_json_fence(text) == '{"a": 1}'


def test_strip_json_fence_strips_surrounding_prose_without_fence():
    text = 'Вот результат:\n{"a": 1}\nНадеюсь, это поможет!'
    assert mt.strip_json_fence(text) == '{"a": 1}'


def test_strip_json_fence_handles_whitespace_around_fence():
    text = '  \n```json\n  {"a": 1}  \n```\n  '
    assert mt.strip_json_fence(text) == '{"a": 1}'
