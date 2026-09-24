"""
Тесты agents/openrouter_client.py — транспортный слой поверх OpenRouter HTTP API.

Единственный сценарий здесь: content=None в ответе (реальный прогон 2026-09-17 —
OpenRouter вернул HTTP 200 с пустым message.content, json.loads(None) уронил весь
процесс TypeError'ом мимо retry/fallback-логики model_transport.py). requests.post
монкипатчится — сети в тестах нет и не должно быть.

Запуск: cd "AI agent content" && python3 -m pytest tests/ -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents import openrouter_client as openrouter_client_mod  # noqa: E402


class _Echo(BaseModel):
    text: str


class _FakeResponse:
    def __init__(self, *, status_code: int = 200, content=..., finish_reason: str = "stop") -> None:
        self.status_code = status_code
        self._content = content
        self._finish_reason = finish_reason
        self.text = "fake"

    def json(self) -> dict:
        message: dict = {}
        if self._content is not ...:
            message["content"] = self._content
        return {"choices": [{"message": message, "finish_reason": self._finish_reason}]}


class _FakeErrorResponse:
    def __init__(self, *, status_code: int, text: str) -> None:
        self.status_code = status_code
        self.text = text


def test_call_structured_retries_on_402_in_flight_budget_exhausted(monkeypatch):
    """
    2026-09-17, реальный прогон: OpenRouter вернул 402 с
    reason="in_flight_budget_exhausted" (временный потолок на число одновременных
    запросов, деньги на месте) — http_status_retryable(402) считает ЛЮБОЙ 402
    фатальным (обычно верно — "закончились деньги"), из-за чего этот конкретный
    случай ронял всю цепочку моделей с одной попытки. Тело ответа теперь
    проверяется на эту конкретную причину и переопределяет retryable=True.
    """
    responses = [
        _FakeErrorResponse(status_code=402, text='{"error":{"code":402,"metadata":{"reason":"in_flight_budget_exhausted"}}}'),
        _FakeResponse(content='{"text": "ok"}'),
    ]

    def fake_post(*args, **kwargs):
        return responses.pop(0)

    monkeypatch.setattr(openrouter_client_mod.requests, "post", fake_post)
    monkeypatch.setattr(openrouter_client_mod.time, "sleep", lambda *_: None)

    result = openrouter_client_mod.call_structured(
        system_prompt="sys", user_content="user", output_model=_Echo,
        api_key="test-key", retries=1, models=[], scan_output=False,
    )
    assert result.text == "ok"


def test_call_structured_raises_immediately_on_genuine_402_insufficient_credits(monkeypatch):
    """Настоящий "закончились деньги" 402 (без in_flight_budget_exhausted) остаётся fatal — 1 попытка."""
    calls = {"n": 0}

    def fake_post(*args, **kwargs):
        calls["n"] += 1
        return _FakeErrorResponse(status_code=402, text='{"error":{"message":"Insufficient credits"}}')

    monkeypatch.setattr(openrouter_client_mod.requests, "post", fake_post)
    monkeypatch.setattr(openrouter_client_mod.time, "sleep", lambda *_: None)

    with pytest.raises(openrouter_client_mod.OpenRouterError):
        openrouter_client_mod.call_structured(
            system_prompt="sys", user_content="user", output_model=_Echo,
            api_key="test-key", retries=2, models=[],
        )
    assert calls["n"] == 1  # fatal -> без ретраев на ту же модель


def test_call_structured_raises_openrouter_error_not_typeerror_on_empty_content(monkeypatch):
    """
    Раньше: json.loads(None) -> необработанный TypeError, крах всего процесса.
    Теперь: классифицированная OpenRouterError (retryable=True) через
    model_transport.run_with_fallback — тот же путь, что и любой другой
    транзиентный сбой транспорта.
    """
    calls = {"n": 0}

    def fake_post(*args, **kwargs):
        calls["n"] += 1
        return _FakeResponse(content=None, finish_reason="content_filter")

    monkeypatch.setattr(openrouter_client_mod.requests, "post", fake_post)
    monkeypatch.setattr(openrouter_client_mod.time, "sleep", lambda *_: None)

    with pytest.raises(openrouter_client_mod.OpenRouterError) as exc_info:
        openrouter_client_mod.call_structured(
            system_prompt="sys", user_content="user", output_model=_Echo,
            api_key="test-key", retries=1, models=[],
        )
    assert "пустой content" in str(exc_info.value)
    assert calls["n"] == 2  # retries=1 -> 2 попытки на единственную модель цепочки


def test_call_structured_recovers_after_one_empty_content_response(monkeypatch):
    """Первая попытка — пустой content (retryable), вторая — валидный ответ: успех, без падения."""
    responses = [
        _FakeResponse(content=None, finish_reason="content_filter"),
        _FakeResponse(content='{"text": "ok"}'),
    ]

    def fake_post(*args, **kwargs):
        return responses.pop(0)

    monkeypatch.setattr(openrouter_client_mod.requests, "post", fake_post)
    monkeypatch.setattr(openrouter_client_mod.time, "sleep", lambda *_: None)

    result = openrouter_client_mod.call_structured(
        system_prompt="sys", user_content="user", output_model=_Echo,
        api_key="test-key", retries=1, models=[], scan_output=False,
    )
    assert isinstance(result, _Echo)
    assert result.text == "ok"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
