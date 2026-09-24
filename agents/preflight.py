"""
preflight.py — дешёвая проверка окружения ПЕРЕД стартом прогона пайплайна,
чтобы падать сразу с понятной причиной, а не посреди Блока C/D после десятков
уже потраченных реальных вызовов.

Реальный кейс, из-за которого это появилось (2026-09-15): прогон дошёл до
Блока D, `claude -p` начал падать из-за непринятого trust-диалога воркспейса
(agents/model_transport.py уже чинит классификацию этой ошибки как fatal — см.
его докстринг), но к этому моменту были уже потрачены реальные вызовы на
Блоки A-C. run_preflight() ловит именно такие конфигурационные проблемы (не
транзиентные сбои сети/провайдера — те по определению нельзя предсказать
заранее) ДО того, как скрипт начнёт что-либо генерировать.

check_claude_cli() делает ОДИН короткий реальный вызов (haiku, "ping") — не
проверка по статическому конфигу: попытка прочитать hasTrustDialogAccepted из
~/.claude.json оказалась ненадёжной (после того как оператор один раз принял
trust-диалог, headless-вызовы в сессии стабильно работали, а флаг в файле всё
равно оставался False). Один дешёвый haiku-пинг честнее любого файла состояния.
check_openrouter() статических ключей не расходует — только смотрит, задана ли
переменная окружения; невалидный, но присутствующий ключ всё равно упадёт при
первом реальном вызове — это уже ловит model_transport.is_fatal_message().

check_xmlriver() — тоже реальный вызов (1 короткий SERP-запрос), не просто
проверка наличия ключей: 2026-09-16 сервис на живом прогоне падал на первой
попытке (code=500 "Выполните перезапрос") и отвечал нормально со второй —
только реальный запрос отличает "ключей нет" от "сервис временно недоступен"
от "всё работает". Требование оператора: живой сбор SERP/конкурентов в Block A
должен работать каждый прогон, и если XMLRIVER недоступен — честно сказать об
этом ДО начала генерации, а не тихо деградировать.
"""

from __future__ import annotations

import os
import sys

from pydantic import BaseModel


class _PingResult(BaseModel):
    model_config = {"extra": "forbid"}
    ok: bool


def check_claude_cli() -> tuple[bool, str]:
    """
    CLI найден в PATH/bundled-пути + реально отвечает. Раньше здесь читался
    флаг hasTrustDialogAccepted из ~/.claude.json — оказалось ненадёжно (после
    того, как оператор один раз принял trust-диалог, headless-вызовы в этой же
    сессии стабильно работали, а файл всё равно показывал False) — статический
    конфиг молчит о реальном состоянии. Вместо гадания по файлу — 1 короткий
    настоящий вызов (haiku, минимальный промпт, без ретраев/фолбэка на другую
    модель — нам нужен честный ответ "работает / не работает", а не 3 модели
    подряд перебирать на одной и той же конфигурационной проблеме).
    """
    from agents import headless_claude as headless_claude_mod

    try:
        headless_claude_mod._resolve_claude_binary()
    except RuntimeError as exc:
        return False, f"claude CLI не найден: {exc}"

    try:
        headless_claude_mod.call_structured(
            system_prompt="Отвечай только полем ok=true.",
            user_content="ping",
            output_model=_PingResult,
            model="claude-haiku-4-5-20251001",
            models=[],
            effort="low",
            timeout_s=30.0,
            retries=0,
        )
    except headless_claude_mod.HeadlessClaudeError as exc:
        return False, f"claude CLI не отвечает на реальный вызов: {exc}"
    return True, "claude CLI найден и реально отвечает"


def check_openrouter(*, required: bool) -> tuple[bool, str]:
    if os.environ.get("OPENROUTER_API_KEY"):
        return True, "OPENROUTER_API_KEY задан"
    if required:
        return False, (
            "OPENROUTER_API_KEY не задан — Block A (OpenRouterClassifierClient) не сможет "
            "классифицировать оси/GAP, а Block C (OpenRouterPassageWriterClient) — писать "
            "пассажи. Экспортируйте переменную (см. .env) перед запуском."
        )
    return True, "OPENROUTER_API_KEY не задан (не требуется для выбранных клиентов)"


def check_xmlriver(*, required: bool) -> tuple[bool, str]:
    """
    Живой пинг XMLRIVER (не просто "ключ задан") — та же логика, что у
    check_claude_cli: 2026-09-16 сервис уже был замечен транзиентно падающим на
    ПЕРВОЙ попытке (code=500 "Выполните перезапрос") и восстанавливающимся на
    второй — честная проверка требует реального вызова, retries по умолчанию
    внутри fetch_google_serp уже это переживают. Запрос оператора: "должен
    работать каждый прогон... если не работает — честный ответ перед началом
    генерации" — блокирует прогон целиком, а не best-effort деградация (в
    отличие от collect_live_serp, который внутри самого прогона переживает
    единичный сбойный запрос из 20).
    """
    import os as _os

    if not (_os.environ.get("XMLRIVER_USER_ID") and _os.environ.get("XMLRIVER_API_KEY")):
        msg = "XMLRIVER_USER_ID/XMLRIVER_API_KEY не заданы — живой сбор SERP/конкурентов в Block A недоступен."
        if required:
            return False, msg
        return True, msg + " (не обязательно для выбранного режима)"

    from integrations import serp_client as serp_client_mod

    try:
        serp_client_mod.fetch_google_serp("тест", groupby=1)
    except Exception as exc:
        msg = f"XMLRIVER не отвечает на реальный запрос: {exc}"
        if required:
            return False, msg
        return True, msg + " (не блокирует — необязательная проверка)"
    return True, "XMLRIVER найден и реально отвечает"


def run_preflight(*, require_openrouter: bool = True, require_xmlriver: bool = True) -> list[str]:
    """Список проблем (человекочитаемые строки); пустой список = можно запускать."""
    problems: list[str] = []
    for ok, message in (
        check_claude_cli(),
        check_openrouter(required=require_openrouter),
        check_xmlriver(required=require_xmlriver),
    ):
        if not ok:
            problems.append(message)
    return problems


def preflight_or_exit(*, require_openrouter: bool = True, require_xmlriver: bool = True) -> None:
    """Для CLI-скриптов: печатает проблемы и завершает процесс (код 1), если они есть."""
    problems = run_preflight(require_openrouter=require_openrouter, require_xmlriver=require_xmlriver)
    if problems:
        print("Preflight-проверка окружения не пройдена — прогон не начат:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        raise SystemExit(1)
