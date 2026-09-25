"""
attribute_map_agent.py — LLM-агент A.12 (правило 3.12): собирает ПЛАНИРУЕМЫЕ
значения 11 классов атрибутов центральной сущности страницы из уже проверенных
источников — A.5 PFS (official source layer) + консенсус конкурентов. Это тот же
принцип, что у A.5: не генерация текста, а извлечение факта под источник.

Зачем отдельный агент, а не код: сопоставление «PFS-строка "Сумма фрибета" =
"10000 ₽"» → класс 4 (Размер) и вычитывание «мин. депозит 100 ₽» из прозы
конкурента — это семантика, не regex (ТЗ 2.5). Но с жёстким предохранителем в
rules/block_a_rules.md §3.12: числовой YMYL-класс без подтверждённого источника
НЕ выводится (пустая карта лучше выдуманной цифры), value — кратчайшая атомарная
форма («15 000 ₽», «7 дней»), которую E.8 потом ищет буквальным вхождением.

Контракт агента (ТЗ раздел 5), как у соседей в пакете:
  INPUT:  target_query + niche-контекст + строки A.5 PFS + фрагменты страниц
          конкурентов + заголовки GAP-карты + список чужих промокодов (T20,
          DO_NOT_MENTION — не источник). НЕ живой поиск (--tools "").
  OUTPUT: AttributeMapResult (structured output), далее конвертируется пайплайном
          в schemas.block_a.BlockA12AttributeMap перед записью в артефакт.
  SYSTEM PROMPT: rules/block_a_rules.md (§3.12 + общий срез Блока A)
  NO SHARED CONTEXT — вызов независим.

Как и весь headless-слой проекта: транспорт — `claude -p`, вживую тем же
порядком, что Anthropic*Client, не прогонялся — см. чекпоинт прогона, не докстринг.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from agents import headless_claude as headless_claude_mod

_RULES_PATH = Path(__file__).resolve().parent.parent.parent / "rules" / "block_a_rules.md"

DEFAULT_MODEL = "claude-opus-5"  # 2026-09-26: оператор запросил opus по умолчанию для всех
# суждений блока A (см. classifier_agent.py); не влияет на реальные прогоны сейчас —
# attribute_map_client остаётся None в production_agents.real_client_set()/headless_client_set().


def load_rules_slice() -> str:
    return _RULES_PATH.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Структурированный формат ответа
# ---------------------------------------------------------------------------


class AttributeMapRowOut(BaseModel):
    model_config = {"extra": "forbid"}

    attribute_class: int = Field(..., ge=1, le=11, description="Номер класса атрибута 1-11 по таблице §3.12")
    value: str = Field(
        ...,
        min_length=1,
        description="Кратчайшая атомарная форма значения, которую писатель воспроизведёт буквально "
        "(число+единица: '15 000 ₽', '7 дней', 'коэф. от 1.4', '18+'), НЕ предложение",
    )
    source_kind: str = Field(
        ..., description="'official_pfs' (значение с офиц. домена, A.5 PFS) | 'competitor_consensus' (>= 2 независимых домена)"
    )
    source: str = Field(
        ..., min_length=1, description="Откуда взято: 'PFS: <parameter>' или 'консенсус: <домен1>, <домен2>'"
    )


class AttributeMapResult(BaseModel):
    model_config = {"extra": "forbid"}

    rows: list[AttributeMapRowOut] = Field(
        default_factory=list,
        description="0-11 строк, максимум одна на класс. Класс без подтверждённого источника просто отсутствует.",
    )
    unresolved_classes: list[int] = Field(
        default_factory=list,
        description="Номера классов 1-11, для которых источника не нашлось (для отчёта, не блокирует)",
    )
    notes: str | None = Field(None, description="Короткое пояснение по спорным/пропущенным классам")


# ---------------------------------------------------------------------------
# Клиент — протокол + headless-реализация + stub для тестов
# ---------------------------------------------------------------------------


class AttributeMapClient(Protocol):
    def build_attribute_map(
        self,
        *,
        target_query: str,
        niche_context: str,
        pfs_rows: list[dict],
        competitor_excerpts: list[dict],
        gap_headings: list[str],
        foreign_codes: list[str],
        rules: str,
    ) -> AttributeMapResult: ...


def _build_user_content(
    *,
    target_query: str,
    niche_context: str,
    pfs_rows: list[dict],
    competitor_excerpts: list[dict],
    gap_headings: list[str],
    foreign_codes: list[str],
) -> str:
    pfs_block = "\n".join(
        f"- {r.get('parameter')!r} = {r.get('value')!r} "
        f"(источник: {r.get('source_url') or '?'}, confidence={r.get('confidence')})"
        for r in pfs_rows
    ) or "(A.5 PFS недоступна — official-домен не дал значений)"

    competitors_block = "\n\n---\n\n".join(
        f"[{c.get('competitor_name', '?')} — {c.get('main_url', '?')}]\n"
        + str(c.get("body_text", ""))[:3500]
        for c in competitor_excerpts
    ) or "(нет сохранённых страниц конкурентов)"

    gap_block = "\n".join(f"- {h}" for h in gap_headings) or "(нет GAP-предложений)"
    foreign_block = ", ".join(foreign_codes) if foreign_codes else "(не обнаружены)"

    return (
        f"Таргетный запрос страницы: {target_query!r}.\n"
        f"Нишевый контекст: {niche_context}\n\n"
        f"Собери карту атрибутов A.12 по правилу 3.12 (таблица 11 классов в системном "
        f"промпте). Каждая строка — только под конкретный источник ниже. Для числовых "
        f"YMYL-классов (3 Цена, 4 Размер, 5 Период, 9 Срок активации) без подтверждённого "
        f"источника класс НЕ включать в rows, добавить его номер в unresolved_classes. "
        f"value — кратчайшая атомарная форма (число+единица), не предложение.\n\n"
        f"A.5 PFS (official source layer, приоритетный источник):\n{pfs_block}\n\n"
        f"Фрагменты страниц конкурентов из топа (источник consensus — значение годится, "
        f"только если совпадает у >= 2 независимых доменов):\n\n{competitors_block}\n\n"
        f"Заголовки GAP-карты (подсказка, какие под-интенты страница обязана закрыть):\n{gap_block}\n\n"
        f"Чужие промокоды (кластер T20 DO_NOT_MENTION — НЕ источник, их условия в карту не переносить):\n{foreign_block}"
    )


class HeadlessAttributeMapClient:
    """AttributeMapClient-протокол поверх `claude -p` (headless Claude Code CLI)."""

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "low") -> None:
        self._model = model
        self._effort = effort

    def build_attribute_map(
        self,
        *,
        target_query: str,
        niche_context: str,
        pfs_rows: list[dict],
        competitor_excerpts: list[dict],
        gap_headings: list[str],
        foreign_codes: list[str],
        rules: str,
    ) -> AttributeMapResult:
        user_content = _build_user_content(
            target_query=target_query, niche_context=niche_context, pfs_rows=pfs_rows,
            competitor_excerpts=competitor_excerpts, gap_headings=gap_headings, foreign_codes=foreign_codes,
        )
        result = headless_claude_mod.call_structured(
            system_prompt=rules, user_content=user_content, output_model=AttributeMapResult,
            model=self._model, effort=self._effort, timeout_s=180.0,
        )
        assert isinstance(result, AttributeMapResult)
        return result


class StubAttributeMapClient:
    """Детерминированный клиент для тестов — тот же паттерн, что StubSemanticGapClient."""

    def __init__(self, result: AttributeMapResult | None = None) -> None:
        self.result = result or AttributeMapResult(
            rows=[AttributeMapRowOut(attribute_class=1, value="фрибет", source_kind="official_pfs", source="PFS: тип поощрения")],
        )
        self.calls: list[str] = []

    def build_attribute_map(
        self,
        *,
        target_query: str,
        niche_context: str,
        pfs_rows: list[dict],
        competitor_excerpts: list[dict],
        gap_headings: list[str],
        foreign_codes: list[str],
        rules: str,
    ) -> AttributeMapResult:
        self.calls.append("build_attribute_map")
        return self.result


# ---------------------------------------------------------------------------
# Конверсия ответа агента -> schema-модель артефакта (вызывается пайплайном A)
# ---------------------------------------------------------------------------


def to_schema_rows(result: AttributeMapResult) -> list[dict]:
    """
    AttributeMapResult (формат агента) -> список dict под schemas.block_a.AttributeMapRow.
    Схлопывает дубли по классу (оставляет первый), молча отбрасывает строки с пустым
    value — конвертация не место для падения, невалидное просто не доезжает до карты.
    """
    seen: set[int] = set()
    out: list[dict] = []
    for row in result.rows:
        if row.attribute_class in seen or not row.value.strip():
            continue
        seen.add(row.attribute_class)
        out.append(
            {
                "attribute_class": row.attribute_class,
                "value": row.value.strip(),
                "source": f"{row.source_kind} | {row.source}",
            }
        )
    return out
