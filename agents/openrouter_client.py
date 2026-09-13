"""
openrouter_client.py — тонкий транспорт поверх OpenRouter (openrouter.ai/api/v1/chat/completions,
OpenAI-совместимый) — общий для всех *_agent.py, тот же архитектурный слот, что
headless_claude.py занимает для `claude -p`. Единая реализация call_structured(),
чтобы не дублировать HTTP-код в каждом OpenRouter*Client.

Модель по умолчанию — google/gemini-3-flash-preview: единственная реально доступная
Gemini 3 модель на текущем OPENROUTER_API_KEY (gemini-3-pro-preview существует как id
на OpenRouter, но вернул "No endpoints found" на момент проверки 2026-08-17 — рано
использовать). Structured output через response_format={"type":"json_schema",
"strict":true} — прогнано вживую 2026-08-17, включая вложенные Pydantic-схемы
($defs/списки моделей), без ретраев.

Добавлено позже (общий слой):
  - inject_policy  — анти-инъекционная преамбула в system (agents/prompt_safety.py);
  - scan_output    — скан ВЫВОДА на инструкцие-подобный фрагмент -> UnsafeOutputError;
  - models         — упорядоченный фолбэк моделей + классификация fatal/retryable
                     по HTTP-статусу (agents/model_transport.py);
  - account        — кросс-процессный лимит RPM/параллелизма (agents/rate_limiter.py).
"""

from __future__ import annotations

import json
import os

import requests
from pydantic import BaseModel

from agents import model_transport, prompt_safety, rate_limiter
from agents.model_transport import TransportError

DEFAULT_MODEL = "google/gemini-3-flash-preview"
_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"


class OpenRouterError(TransportError):
    """HTTP прошёл, но нет валидного structured-output — либо провайдер вернул ошибку.

    Подкласс TransportError: .retryable (по HTTP-статусу) и .model для
    model_transport.run_with_fallback."""


def call_structured(
    *,
    system_prompt: str,
    user_content: str,
    output_model: type[BaseModel],
    model: str = DEFAULT_MODEL,
    models: list[str] | None = None,
    api_key: str | None = None,
    timeout_s: float = 90.0,
    retries: int = 1,
    account: str = "openrouter",
    inject_policy: bool = True,
    scan_output: bool = True,
) -> BaseModel:
    key = api_key or os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY не найден ни в аргументе, ни в окружении")

    system = prompt_safety.with_policy(system_prompt) if inject_policy else system_prompt
    chain = model_transport.model_chain(model, models)

    def _attempt(mdl: str, attempt: int) -> BaseModel:
        try:
            with rate_limiter.throttle(account):
                response = requests.post(
                    _ENDPOINT,
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json={
                        "model": mdl,
                        "messages": [
                            {"role": "system", "content": system},
                            {"role": "user", "content": user_content},
                        ],
                        "response_format": {
                            "type": "json_schema",
                            "json_schema": {
                                "name": output_model.__name__,
                                "strict": True,
                                "schema": output_model.model_json_schema(),
                            },
                        },
                    },
                    timeout=timeout_s,
                )
        except requests.RequestException as exc:  # сеть/таймаут — повторяемо
            raise OpenRouterError(f"OpenRouter ({mdl}): сетевой сбой: {exc}", model=mdl)

        if response.status_code >= 400:
            raise OpenRouterError(
                f"OpenRouter ({mdl}) HTTP {response.status_code}: {response.text[:1000]!r}",
                retryable=model_transport.http_status_retryable(response.status_code),
                model=mdl,
            )

        payload = response.json()
        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError):
            raise OpenRouterError(
                f"Неожиданная форма ответа OpenRouter ({mdl}): {payload!r}", model=mdl
            )

        obj = output_model.model_validate(json.loads(content))
        if scan_output:
            prompt_safety.scan_output_for_instructions(obj)  # UnsafeOutputError -> наружу, без ретрая
        return obj

    return model_transport.run_with_fallback(
        models=chain, attempt_fn=_attempt, per_model_retries=retries
    )
