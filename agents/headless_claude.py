"""
headless_claude.py — тонкий адаптер поверх `claude -p` (headless-режим Claude
Code CLI) вместо `anthropic.Anthropic().messages.parse()`. Причина: в этой среде
нет рабочего ANTHROPIC_API_KEY, зато есть Claude Code с аутентификацией через
подписку пользователя (`claude` CLI, subprocess) — см. обсуждение в сессии.

Заменяет ТОЛЬКО транспорт (как вызывается модель), не меняет ни один Protocol
(ClassifierClient/LeadWriterClient/PassageWriterClient/PassageAuditorClient/
TripletGeneratorClient/ConsensusCheckClient) и не трогает pipeline.py — каждый
Anthropic*Client в agents/block_*/*_agent.py получает соседа Headless*Client,
реализующего тот же протокол, с тем же конструктором (model, effort).

Механизм: `claude -p <user_content> --system-prompt <rules> --json-schema
<pydantic_model.model_json_schema()> --output-format json --tools ""
--no-session-persistence [--model] [--effort]`. CLI возвращает один JSON-объект
в stdout; поле `structured_output` — уже провалидированный по схеме JSON-объект
(валидацию делает сам CLI на основе json-schema, до вывода) — passed через
`Model.model_validate()` для получения того же Pydantic-инстанса, что вернул бы
`response.parsed_output` у Anthropic SDK.

`--tools ""` отключает файловые/bash-тулы: агенты пайплайна не должны читать
файлы или исполнять код — та же изоляция контекста, что даёт прямой API-вызов.
`--no-session-persistence` — каждый вызов независим, без истории (ТЗ 2.4: "без
общего контекста"), совпадает с тем, что каждый Anthropic*Client создаёт новый
messages.create() без threading истории.

Честная оговорка: subprocess-вызов CLI — это другой транспортный путь, чем
прямой HTTPS-запрос к api.anthropic.com (SDK), с других издержками (холодный
старт CLI-процесса, отдельный биллинг через подписку, а не per-token API-ключ).
Раз в сессии прогнан ровно один живой вызов (classify_axes) — остальные роли
не проверены вживую тем же порядком, каким Anthropic*Client был непроверенным
до этого момента.
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
from pathlib import Path

from pydantic import BaseModel

from agents import model_transport, observability, prompt_safety, rate_limiter
from agents.model_transport import TransportError

# Glob вместо жёстко зашитой версии — VS Code extension обновляется, версия в
# пути (2.1.223) сдвинется при следующем апдейте расширения.
_BUNDLED_BINARY_GLOB = (
    "/Users/vasilijpotanihin/.vscode/extensions/anthropic.claude-code-*"
    "/resources/native-binary/claude"
)


def _resolve_claude_binary() -> str:
    on_path = shutil.which("claude")
    if on_path:
        return on_path
    candidates = sorted(glob.glob(_BUNDLED_BINARY_GLOB), reverse=True)  # новейшая версия первой
    for candidate in candidates:
        if Path(candidate).exists():
            return candidate
    raise RuntimeError(
        "Claude Code CLI не найден ни в PATH, ни по известным bundled-путям "
        f"({_BUNDLED_BINARY_GLOB}). Установите CLI или поправьте _BUNDLED_BINARY_GLOB."
    )


class HeadlessClaudeError(TransportError):
    """CLI вернул is_error=True, ненулевой код возврата, либо structured_output отсутствует.

    Подкласс TransportError: несёт .retryable (по умолчанию True) и .model, чтобы
    model_transport.run_with_fallback различал «повторить / взять следующую модель»
    и «стоп» (auth / баланс / отключённый аккаунт)."""


# Фолбэк по умолчанию, когда models не задан явно: retryable-сбой (overloaded,
# таймаут, пустой structured_output) уводит на следующую модель; fatal (auth,
# баланс, лимит подписки) останавливает сразу и цепочку не трогает. Выключить —
# LLM_FALLBACK_DISABLE=1.
FALLBACK_CHAINS: dict[str, list[str]] = {
    "claude-opus-5": ["claude-sonnet-5"],
    "claude-sonnet-5": ["claude-haiku-4-5-20251001"],
}


def _resolve_chain(model: str, models: list[str] | None) -> list[str]:
    if models is not None:
        extra = models
    elif os.environ.get("LLM_FALLBACK_DISABLE") == "1":
        extra = []
    else:
        extra = FALLBACK_CHAINS.get(model, [])
    return model_transport.model_chain(model, extra)


def call_structured(
    *,
    system_prompt: str,
    user_content: str,
    output_model: type[BaseModel],
    model: str = "claude-opus-5",
    models: list[str] | None = None,
    effort: str | None = None,
    timeout_s: float = 180.0,
    retries: int = 2,
    account: str = "anthropic",
    inject_policy: bool = True,
    scan_output: bool = True,
    block: str | None = None,
    agent: str | None = None,
) -> BaseModel:
    """
    Один headless-вызов `claude -p`, structured output через --json-schema.
    Возвращает провалидированный инстанс output_model — тот же контракт, что
    Anthropic*Client._parse()/messages.parse(...).parsed_output.

    retries — сколько РАЗ ПОВТОРИТЬ вызов ЭТОЙ модели при таймауте/пустом
    ответе, прежде чем перейти к следующей модели цепочки. Без этого один
    зависший вызов на 20-30-й позиции длинного прогона (Block C — десятки
    вызовов подряд) роняет весь прогон целиком — обнаружено на реальном
    прогоне, где write_passage подвис и упёрся в timeout_s после ~20 успешных.

    models — упорядоченный фолбэк ПОСЛЕ model (напр. ["claude-sonnet-5"]):
    retryable-сбой основной модели ведёт к следующей, fatal (auth/баланс) —
    останавливает сразу (agents/model_transport.py). Если не задан — берётся
    FALLBACK_CHAINS.get(model) (выключается LLM_FALLBACK_DISABLE=1); [] — только
    сама model, без фолбэка.

    inject_policy — дописать в начало system-промпта анти-инъекционную преамбулу
    (agents/prompt_safety.py). scan_output — проверить ВЫВОД на инструкцие-
    подобный / инъекционный фрагмент и поднять UnsafeOutputError, если найден.

    account — ключ кросс-процессного лимитера RPM/параллелизма
    (agents/rate_limiter.py).

    block/agent — метки для observability.py, напр. block="block_c",
    agent="passage_writer_agent" — попадают в трейс каждой попытки вызова.
    Опциональны (по умолчанию None -> "unknown" в трейсе) — не ломает старых
    вызывающих.
    """
    binary = _resolve_claude_binary()
    schema = json.dumps(output_model.model_json_schema(), ensure_ascii=False)
    system = prompt_safety.with_policy(system_prompt) if inject_policy else system_prompt
    chain = _resolve_chain(model, models)

    def _attempt(mdl: str, attempt: int) -> BaseModel:
        args = [
            binary, "-p", user_content,
            "--output-format", "json",
            "--tools", "",
            "--no-session-persistence",
            "--system-prompt", system,
            "--json-schema", schema,
            "--model", mdl,
        ]
        if effort:
            args += ["--effort", effort]

        with rate_limiter.throttle(account):
            # Трейс — ВНУТРИ throttle() (см. agents/observability.py docstring
            # trace_llm_call): латентность должна мерить сам subprocess-вызов,
            # не время ожидания слота лимитера.
            with observability.trace_llm_call(
                block=block or "unknown", agent=agent or "unknown", provider="anthropic",
                model=mdl, system_prompt=system, user_content=user_content, attempt=attempt,
            ) as outcome:
                try:
                    proc = subprocess.run(
                        args, capture_output=True, text=True, timeout=timeout_s,
                        env={**os.environ},  # наследует auth-сессию Claude Code (подписка), не ANTHROPIC_API_KEY
                        stdin=subprocess.DEVNULL,  # без этого CLI ждёт 3с stdin ("proceeding without it") —
                        # в фоновом/непривязанном к TTY процессе (run_in_background) это иногда обрывается
                        # кодом 1 без stderr; явный DEVNULL убирает ожидание и гонку целиком
                    )
                except subprocess.TimeoutExpired:
                    raise HeadlessClaudeError(
                        f"`claude -p` ({mdl}) завис дольше {timeout_s}с (попытка {attempt + 1})", model=mdl
                    )

                if proc.returncode != 0:
                    raise HeadlessClaudeError(
                        f"`claude -p` ({mdl}) завершился с кодом {proc.returncode}. stderr: {proc.stderr[:2000]!r}",
                        retryable=not model_transport.is_fatal_message(proc.stderr),
                        model=mdl,
                    )

                try:
                    payload = json.loads(proc.stdout)
                except json.JSONDecodeError as exc:
                    raise HeadlessClaudeError(
                        f"CLI ({mdl}) вернул невалидный JSON в stdout: {exc}. Сырой вывод: {proc.stdout[:2000]!r}",
                        model=mdl,
                    )

                if payload.get("is_error"):
                    raise HeadlessClaudeError(
                        f"CLI ({mdl}) сообщил об ошибке: {payload.get('result')!r}",
                        retryable=not model_transport.is_fatal_message(str(payload.get("result"))),
                        model=mdl,
                    )

                structured = payload.get("structured_output")
                if structured is None:
                    raise HeadlessClaudeError(
                        f"CLI ({mdl}) не вернул structured_output (stop_reason={payload.get('stop_reason')!r}). "
                        f"result={payload.get('result')!r}",
                        model=mdl,
                    )

                obj = output_model.model_validate(structured)
                if scan_output:
                    prompt_safety.scan_output_for_instructions(obj)  # UnsafeOutputError -> наружу, без ретрая

                # Схема headless-JSON от `claude -p --output-format json`: usage.
                # input_tokens/output_tokens — НЕ прогнано против живого payload с
                # этим полем в этой сессии (см. докстринг модуля про единственный
                # живой вызов) — .get() с дефолтом на случай, если поле называется
                # иначе или отсутствует в какой-то версии CLI.
                usage = payload.get("usage") or {}
                outcome.ok = True
                outcome.response_text = json.dumps(structured, ensure_ascii=False)
                outcome.prompt_tokens = usage.get("input_tokens")
                outcome.completion_tokens = usage.get("output_tokens")
                return obj

    return model_transport.run_with_fallback(
        models=chain, attempt_fn=_attempt, per_model_retries=retries
    )
