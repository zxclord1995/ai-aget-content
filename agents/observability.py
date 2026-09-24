"""
observability.py — трекинг LLM-вызовов (agents/openrouter_client.py,
agents/headless_claude.py): промпт, ответ, токены, латентность, имя блока/агента.

Тот же dual/multi-backend паттерн, что у orchestrator/artifact_store.py и
journal.py (Protocol + несколько реализаций, выбор через env, а не через
жёсткую привязку к одному вендору):
  - NoopLlmCallTracer    — по умолчанию, ничего никуда не пишет.
  - JsonlLlmCallTracer   — диск, без внешних зависимостей (как FileArtifactStore).
  - LogfireLlmCallTracer — pip install logfire, опционально.

Почему Logfire, а не Arize Phoenix (второй кандидат из задачи): вся кодовая
база уже насквозь на Pydantic (Block*Artifact/*Client — BaseModel), и Logfire
делает Pydantic-объекты first-class в спане без доп. сериализации. Оба тут
всё равно не дают "автоинструментации из коробки" — нет ни LangChain, ни
LlamaIndex, ни OpenAI/Anthropic SDK (транспорт свой: subprocess `claude -p` в
headless_claude.py + голый requests в openrouter_client.py) — instrumentation
в любом случае ручная, поэтому решающим было именно "не требует поднимать
локальный сервис": `logfire.configure(send_to_logfire=False)` работает офлайн
(вывод в консоль), `send_to_logfire=True` с LOGFIRE_TOKEN шлёт в облачный
проект. Phoenix для локального UI требует поднять `phoenix.launch_app()`
отдельным процессом — вариант тоже рабочий, но тяжелее для "легковесно".

Честная оговорка (как у PostgresArtifactStore/PostgresHumanReviewQueue в
CLAUDE.md, "Известные ограничения"): LogfireLlmCallTracer НЕ прогнан против
живого проекта Logfire в этой среде — нет сети/токена. JsonlLlmCallTracer
прогнан и покрыт tests/test_observability.py.

Включение (по умолчанию — Noop, обычные прогоны и тесты не пишут никуда):
  LOGFIRE_TOKEN=...       -> LogfireLlmCallTracer (нужен `pip install logfire`;
                             если пакет не установлен — тихий откат на Jsonl/Noop
                             ниже, тот же принцип, что у остальных опциональных
                             интеграций проекта, см. CLAUDE.md про GOOGLE_KNOWLEDGE_GRAPH_API_KEY)
  LLM_TRACE_LOG_DIR=path  -> JsonlLlmCallTracer (path/llm_calls.jsonl), если
                             LOGFIRE_TOKEN не задан или недоступен
  ничего не задано        -> NoopLlmCallTracer
  LLM_TRACE_MAX_CHARS=N   -> обрезка prompt/response в записи (дефолт 4000,
                             только JsonlLlmCallTracer — Logfire обрезает сам)
"""

from __future__ import annotations

import contextlib
import json
import os
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Protocol


@dataclass
class LlmCallRecord:
    call_id: str
    block: str
    agent: str
    provider: str
    model: str
    attempt: int
    system_prompt: str
    user_content: str
    latency_s: float
    ok: bool
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    response_text: str | None = None
    error: str | None = None


@dataclass
class LlmCallOutcome:
    """
    Заполняется вызывающим кодом ВНУТРИ `with trace_llm_call(...) as outcome:`.
    Обёртка ниже не знает формат usage конкретного провайдера (OpenRouter отдаёт
    OpenAI-совместимый {"prompt_tokens","completion_tokens"}, headless `claude -p`
    — другой JSON, {"usage": {"input_tokens","output_tokens", ...}}) — угадывать
    их здесь значило бы дублировать знание о проводе внутри общего модуля.
    """

    ok: bool = False
    response_text: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    error: str | None = None


class LlmCallTracer(Protocol):
    def record(self, rec: LlmCallRecord) -> None: ...


class NoopLlmCallTracer:
    def record(self, rec: LlmCallRecord) -> None:
        return None


class JsonlLlmCallTracer:
    """
    Один JSONL-файл, без внешних зависимостей — тот же честный дефолт-бэкенд,
    что FileArtifactStore/FileTransitionJournal (диск вместо непроверенного в
    этой среде внешнего сервиса). Полный prompt/response пишется целиком,
    только обрезается до LLM_TRACE_MAX_CHARS символов — на многочасовых
    прогонах Block C (десятки вызовов на страницу) это единственная защита от
    неограниченно растущего файла.
    """

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._max_chars = int(os.environ.get("LLM_TRACE_MAX_CHARS", "4000"))

    def _trim(self, text: str | None) -> str | None:
        if text is None:
            return None
        return text if len(text) <= self._max_chars else text[: self._max_chars] + "…[truncated]"

    def record(self, rec: LlmCallRecord) -> None:
        row = {
            "call_id": rec.call_id, "ts": time.time(), "block": rec.block, "agent": rec.agent,
            "provider": rec.provider, "model": rec.model, "attempt": rec.attempt,
            "latency_s": round(rec.latency_s, 3), "ok": rec.ok,
            "prompt_tokens": rec.prompt_tokens, "completion_tokens": rec.completion_tokens,
            "system_prompt": self._trim(rec.system_prompt), "user_content": self._trim(rec.user_content),
            "response_text": self._trim(rec.response_text), "error": rec.error,
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        # Только append, без чтения — короткая строка одним write() атомарна на
        # POSIX даже при параллельных процессах (Block C гоняет параллельные
        # прогоны, см. agents/rate_limiter.py), отдельный flock, в отличие от
        # rate_limiter.py, тут не нужен именно поэтому.
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


class LogfireLlmCallTracer:
    """pip install logfire. НЕ прогнано вживую в этой среде — см. докстринг модуля."""

    def __init__(self, token: str | None) -> None:
        import logfire  # ImportError -> наружу; default_tracer() ловит и откатывается

        self._logfire = logfire
        logfire.configure(send_to_logfire=bool(token), token=token, service_name="ai-agent-content")

    def record(self, rec: LlmCallRecord) -> None:
        with self._logfire.span(
            "llm_call", block=rec.block, agent=rec.agent, provider=rec.provider,
            model=rec.model, attempt=rec.attempt,
        ) as span:
            span.set_attributes({
                "latency_s": rec.latency_s, "ok": rec.ok,
                "prompt_tokens": rec.prompt_tokens, "completion_tokens": rec.completion_tokens,
                "system_prompt": rec.system_prompt, "user_content": rec.user_content,
                "response_text": rec.response_text, "error": rec.error,
            })


_tracer_singleton: LlmCallTracer | None = None


def default_tracer() -> LlmCallTracer:
    """Ленивая инициализация + кэш на процесс — не пересоздавать Logfire-клиент
    на каждый вызов LLM (их десятки на страницу в Block C)."""
    global _tracer_singleton
    if _tracer_singleton is not None:
        return _tracer_singleton

    token = os.environ.get("LOGFIRE_TOKEN")
    if token:
        try:
            _tracer_singleton = LogfireLlmCallTracer(token)
            return _tracer_singleton
        except ImportError:
            pass  # LOGFIRE_TOKEN задан, пакет не установлен -> откат на Jsonl/Noop ниже

    log_dir = os.environ.get("LLM_TRACE_LOG_DIR")
    if log_dir:
        _tracer_singleton = JsonlLlmCallTracer(Path(log_dir) / "llm_calls.jsonl")
        return _tracer_singleton

    _tracer_singleton = NoopLlmCallTracer()
    return _tracer_singleton


def reset_tracer_for_tests() -> None:
    """Сбросить синглтон между тестами/после смены env-переменных."""
    global _tracer_singleton
    _tracer_singleton = None


@contextlib.contextmanager
def trace_llm_call(
    *,
    block: str,
    agent: str,
    provider: str,
    model: str,
    system_prompt: str,
    user_content: str,
    attempt: int = 0,
    tracer: LlmCallTracer | None = None,
) -> Iterator[LlmCallOutcome]:
    """
    Оборачивает ОДНУ попытку вызова провайдера (см. `_attempt()` внутри
    openrouter_client.call_structured()/headless_claude.call_structured()) —
    не весь call_structured() с ретраями/фолбэком целиком: иначе латентность и
    токены нескольких попыток схлопнутся в одну запись и станет не видно,
    какая именно попытка подвисла или на какой модели цепочки съелись токены.

    Использование (см. правки в openrouter_client.py/_attempt):

        outcome = LlmCallOutcome()
        with rate_limiter.throttle(account):
            with trace_llm_call(
                block=block, agent=agent, provider="openrouter", model=mdl,
                system_prompt=system, user_content=user_content, attempt=attempt,
            ) as outcome:
                response = requests.post(...)
                ...
                outcome.ok = True
                outcome.response_text = content
                outcome.prompt_tokens = usage.get("prompt_tokens")
                outcome.completion_tokens = usage.get("completion_tokens")
        return obj

    Исключение внутри `with` НЕ гасится — уходит наружу как обычно (к
    model_transport.run_with_fallback за ретраем/фолбэком); здесь оно только
    попадает в запись трейса как ok=False + error, поведение ретраев не меняет.

    Порядок относительно rate_limiter.throttle(): вызывать ВНУТРИ throttle()
    (после получения слота), не снаружи, как в примере выше — иначе в
    latency_s попадёт время ожидания слота лимитера, а не время самого
    запроса, и метрика латентности провайдера станет бесполезной. Конфликтов
    по блокировкам между ними нет и не может быть по построению: throttle()
    берёт межпроцессный fcntl-лок на файл состояния аккаунта, а трейсер здесь
    — либо чистый in-process no-op, либо append-only запись в СВОЙ файл
    (JsonlLlmCallTracer), либо исходящий сетевой вызов к Logfire — ни один из
    них не трогает лок rate_limiter'а и не блокирует его.

    Бонус: как любой @contextlib.contextmanager, это можно использовать и как
    декоратор (`@trace_llm_call(...)` на всю функцию) — здесь оставлено как
    context manager, потому что нужен доступ к `outcome` ВНУТРИ вызова, чтобы
    заполнить usage/response до его окончания.
    """
    started = time.monotonic()
    outcome = LlmCallOutcome()
    active_tracer = tracer or default_tracer()
    try:
        yield outcome
    except Exception as exc:
        outcome.ok = False
        outcome.error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        active_tracer.record(LlmCallRecord(
            call_id=uuid.uuid4().hex[:12], block=block, agent=agent, provider=provider, model=model,
            attempt=attempt, system_prompt=system_prompt, user_content=user_content,
            latency_s=time.monotonic() - started, ok=outcome.ok,
            prompt_tokens=outcome.prompt_tokens, completion_tokens=outcome.completion_tokens,
            response_text=outcome.response_text, error=outcome.error,
        ))
