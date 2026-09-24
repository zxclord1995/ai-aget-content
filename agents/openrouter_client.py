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
import time

import requests
from pydantic import BaseModel

from agents import model_transport, observability, prompt_safety, rate_limiter
from agents.model_transport import TransportError

DEFAULT_MODEL = "google/gemini-3-flash-preview"
_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"


class OpenRouterError(TransportError):
    """HTTP прошёл, но нет валидного structured-output — либо провайдер вернул ошибку.

    Подкласс TransportError: .retryable (по HTTP-статусу) и .model для
    model_transport.run_with_fallback."""


def _patch_schema_for_openai_strict(schema: dict) -> dict:
    """
    Pydantic.model_json_schema() пишет валидную JSON Schema, но OpenAI-совместимый
    strict structured output (в отличие от Anthropic/claude -p, который принимает
    схему как есть) требует на КАЖДОМ вложенном object дополнительно:
      1. "additionalProperties": false — Pydantic ставит это только когда модель
         сама объявляет model_config extra="forbid", а забыть про это на ОДНОЙ из
         вложенных моделей легко (реальный кейс: PassageDraftTableRow в
         agents/block_c/passage_writer_agent.py — не было extra="forbid").
      2. "required" содержит ВСЕ ключи из "properties", включая поля со значением
         по умолчанию (Pydantic исключает их из required, раз они необязательны
         на уровне Python — в strict-схеме OpenAI это ошибка "Missing '<поле>'").
         Опциональность поля со значением по умолчанию всё равно видна из самого
         type/default в схеме, strict-контракт этого не убирает.
    Патчим схему пост-фактум здесь, а не полагаемся на то, что каждый будущий
    *_agent.py вручную продублирует оба правила на каждой вложенной модели — один
    общий транспорт, один общий фикс.
    """
    if isinstance(schema, dict):
        if schema.get("type") == "object" or "properties" in schema:
            schema.setdefault("additionalProperties", False)
            if "properties" in schema:
                schema["required"] = list(schema["properties"].keys())
        for value in schema.values():
            _patch_schema_for_openai_strict(value)
    elif isinstance(schema, list):
        for item in schema:
            _patch_schema_for_openai_strict(item)
    return schema


def call_structured(
    *,
    system_prompt: str,
    user_content: str,
    output_model: type[BaseModel],
    model: str = DEFAULT_MODEL,
    models: list[str] | None = None,
    api_key: str | None = None,
    timeout_s: float = 90.0,
    # 1 (было) означало всего 2 попытки на транзиентный сбой без фолбэка на другую
    # модель (FALLBACK_CHAINS в model_transport.py не знает OpenRouter-модели) —
    # реальный обрыв SSL посреди Block C (2026-09-16) убил весь многочасовой прогон
    # на одной SSL EOF-ошибке. 3 — тот же порядок, что у headless_claude.py (2).
    retries: int = 3,
    account: str = "openrouter",
    inject_policy: bool = True,
    scan_output: bool = True,
    block: str | None = None,
    agent: str | None = None,
) -> BaseModel:
    """
    block/agent — метки для observability.py (agents/observability.py), напр.
    block="block_c", agent="passage_writer_agent" — попадают в трейс каждой
    попытки вызова (см. _attempt ниже). Опциональны и по умолчанию None
    ("unknown" в трейсе) — вызывающие *_agent.py, которые их ещё не передают,
    продолжают работать как раньше, просто без метки блока/агента в трейсе.
    """
    key = api_key or os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY не найден ни в аргументе, ни в окружении")

    system = prompt_safety.with_policy(system_prompt) if inject_policy else system_prompt
    chain = model_transport.model_chain(model, models)
    schema = _patch_schema_for_openai_strict(output_model.model_json_schema())

    def _attempt(mdl: str, attempt: int) -> BaseModel:
        if attempt > 0:
            # Короткая пауза перед повтором — обрыв TCP/SSL-соединения (реальный
            # кейс: SSLEOFError) почти всегда транзиентен, но мгновенный повтор на
            # той же сети иногда сразу повторяет ту же ошибку; экспоненциальная
            # пауза (headless_claude.py такой не имеет — там другой транспорт,
            # subprocess, не голый HTTP-сокет) даёт сети время восстановиться.
            time.sleep(min(2 ** attempt, 10))
        with rate_limiter.throttle(account):
            # Трейс — ВНУТРИ throttle() (см. agents/observability.py docstring
            # trace_llm_call): латентность должна мерить сам запрос, не время
            # ожидания слота лимитера.
            with observability.trace_llm_call(
                block=block or "unknown", agent=agent or "unknown", provider="openrouter",
                model=mdl, system_prompt=system, user_content=user_content, attempt=attempt,
            ) as outcome:
                try:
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
                                    "schema": schema,
                                },
                            },
                        },
                        timeout=timeout_s,
                    )
                except requests.RequestException as exc:  # сеть/таймаут — повторяемо
                    raise OpenRouterError(f"OpenRouter ({mdl}): сетевой сбой: {exc}", model=mdl)

                if response.status_code >= 400:
                    # 402 обычно значит "закончились деньги" (fatal, http_status_retryable
                    # так и классифицирует) — но реальный прогон 2026-09-17 поймал 402 с
                    # reason="in_flight_budget_exhausted": временный потолок на число
                    # ОДНОВРЕМЕННЫХ запросов ("Retry after in-flight requests settle"),
                    # не исчерпание баланса. Деньги на счету те же, лимит открывается сам
                    # по себе через какое-то время — фатально останавливать всю цепочку
                    # моделей тут неверно, это тот же класс сбоя, что 429.
                    retryable = model_transport.http_status_retryable(response.status_code)
                    if response.status_code == 402 and "in_flight_budget_exhausted" in response.text:
                        retryable = True
                    raise OpenRouterError(
                        f"OpenRouter ({mdl}) HTTP {response.status_code}: {response.text[:1000]!r}",
                        retryable=retryable,
                        model=mdl,
                    )

                payload = response.json()
                try:
                    content = payload["choices"][0]["message"]["content"]
                except (KeyError, IndexError):
                    raise OpenRouterError(
                        f"Неожиданная форма ответа OpenRouter ({mdl}): {payload!r}", model=mdl
                    )

                # content=None — реальный прогон 2026-09-17: OpenRouter иногда отдаёт
                # HTTP 200 с валидной structured-output схемой в запросе, но пустым
                # message.content (finish_reason не 'stop', либо провайдер вернул null
                # вместо текста) — json.loads(None) падал TypeError'ом мимо всей
                # fatal/retryable классификации model_transport.py, роняя процесс так же,
                # как необработанный HeadlessClaudeError. Пустой ответ — тот же случай,
                # что уже обрабатывает headless_claude.py (retries + переход на
                # следующую модель), а не повод падать без единой попытки.
                if not content:
                    raise OpenRouterError(
                        f"OpenRouter ({mdl}) вернул пустой content (finish_reason={payload['choices'][0].get('finish_reason')!r})",
                        model=mdl,
                    )
                obj = output_model.model_validate(json.loads(model_transport.strip_json_fence(content)))
                if scan_output:
                    prompt_safety.scan_output_for_instructions(obj)  # UnsafeOutputError -> наружу, без ретрая

                usage = payload.get("usage") or {}
                outcome.ok = True
                outcome.response_text = content
                outcome.prompt_tokens = usage.get("prompt_tokens")
                outcome.completion_tokens = usage.get("completion_tokens")
                return obj

    return model_transport.run_with_fallback(
        models=chain, attempt_fn=_attempt, per_model_retries=retries
    )
