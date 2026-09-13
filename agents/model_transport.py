"""
model_transport.py — общая классификация сбоев LLM-вызова (повторять / брать
следующую модель / остановиться) и раннер упорядоченной цепочки моделей.

До этого headless_claude / openrouter_client просто ретраили ОДНУ И ТУ ЖЕ
модель N раз и на таймаут, и на «401 Invalid API key». Первое — бессмысленно
тратит попытки на невосстановимой ошибке; второго вообще быть не должно (auth /
пустой баланс / отключённый аккаунт — стоп сразу, а не 3 круга).

Модель ошибки:
  - TransportError.retryable == True  -> сбой самой модели/провайдера/сети:
    повторить эту модель, потом перейти к следующей в цепочке.
  - TransportError.retryable == False -> auth / оплата / отключённый аккаунт /
    заведомо неисправимый запрос: остановить весь вызов немедленно.

run_with_fallback() перебирает цепочку [primary, *extra] с per-model ретраями и
единой обработкой fatal.
"""

from __future__ import annotations

from typing import Callable, Sequence, TypeVar

T = TypeVar("T")


class TransportError(RuntimeError):
    """Сбой транспорта LLM. retryable=False => остановиться, не перебирать цепочку."""

    def __init__(self, message: str, *, retryable: bool = True, model: str | None = None) -> None:
        self.retryable = retryable
        self.model = model
        super().__init__(message)


# Подстроки (в нижнем регистре), однозначно означающие невосстановимое в рамках
# прогона состояние: ключ, оплата, статус аккаунта, лимит подписки.
_FATAL_SUBSTRINGS: tuple[str, ...] = (
    "invalid api key",
    "invalid x-api-key",
    "incorrect api key",
    "authentication_error",
    "authentication error",
    "could not resolve authentication",
    "no auth credentials",
    "unauthorized",
    "permission_error",
    "credit balance is too low",
    "insufficient_quota",
    "insufficient credits",
    "payment required",
    "billing",
    "account is inactive",
    "account has been disabled",
    "account_deactivated",
    "usage limit reached",
    "exceeded your current quota",
)

# Подстроки, явно означающие «повторяемо» — на случай, если рядом мелькнёт слово
# из fatal-списка (напр. «rate limit» рядом с «quota»).
_RETRYABLE_HINTS: tuple[str, ...] = (
    "rate limit",
    "rate_limit",
    "overloaded",
    "timeout",
    "timed out",
    "temporarily unavailable",
    "service unavailable",
    "bad gateway",
    "gateway timeout",
    "no endpoints found",
    "try again",
)


def is_fatal_message(text: str | None) -> bool:
    """True, если текст ошибки означает невосстановимое (auth/оплата/аккаунт)."""
    if not text:
        return False
    low = text.lower()
    if any(h in low for h in _RETRYABLE_HINTS):
        return False
    return any(s in low for s in _FATAL_SUBSTRINGS)


def http_status_retryable(status: int) -> bool:
    """
    Классификация HTTP-статуса OpenAI-совместимого API.
      401 / 402 / 403 -> fatal (auth / оплата / доступ)
      429 и 5xx       -> retryable (провайдер/лимит — помочь может пауза и другая модель)
      прочие 4xx      -> fatal (кривой запрос: та же схема упадёт и на след. модели)
    """
    if status in (401, 402, 403):
        return False
    if status == 429 or 500 <= status <= 599:
        return True
    return False


def model_chain(primary: str, extra: Sequence[str] | None) -> list[str]:
    """[primary, *extra] без дублей, с сохранением порядка."""
    seen: set[str] = set()
    out: list[str] = []
    for m in [primary, *(extra or [])]:
        if m and m not in seen:
            seen.add(m)
            out.append(m)
    return out


def run_with_fallback(
    *,
    models: Sequence[str],
    attempt_fn: Callable[[str, int], T],
    per_model_retries: int,
) -> T:
    """
    Перебор цепочки моделей. Для каждой модели — до (per_model_retries + 1)
    попыток; retryable-сбой ведёт к следующей попытке, затем к следующей модели;
    fatal-сбой (TransportError.retryable=False) поднимается сразу.

    attempt_fn(model, attempt_index) -> результат либо raise TransportError.
    """
    if not models:
        raise ValueError("model_chain пуст")

    last_exc: TransportError | None = None
    for model in models:
        for attempt in range(per_model_retries + 1):
            try:
                return attempt_fn(model, attempt)
            except TransportError as exc:
                exc.model = exc.model or model
                last_exc = exc
                if not exc.retryable:
                    raise
                continue
    assert last_exc is not None
    raise last_exc
