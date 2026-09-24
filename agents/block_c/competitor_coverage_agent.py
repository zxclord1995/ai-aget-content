"""
competitor_coverage_agent.py — ОДИН LLM-вызов на страницу: по нашему outline
(H2 + ось) и корпусу страниц конкурентов из топа выдаёт по каждому H2 разбор
«как эту тему кроют конкуренты» — паттерн (с чего начинают, каким форматом,
какие конкретные факты, чего не хватает, тон, объём), НЕ пересказ и НЕ цитаты.

Зачем модель, а не строковый срез (agents/block_c/passage_context.build_competitor_excerpts):
str.find() по body_text ловит навигацию/виджеты и рвёт по фиксированному окну;
«как об этой теме пишут люди» — это чтение прозы, не regex. Результат — описание
структуры/тона, которое писатель пассажа получает как ориентир (и обгоняет по
фактам), + поле format закрывает заодно выбор формата пассажа (пункт 2 обсуждения).

Живёт в Block C, а не A: нужен готовый outline (Block B). Опционально — если
клиент не передан, passage_context падает обратно на строковый срез.

Контракт (ТЗ 5): INPUT — outline + competitors (name/body_text/classified headings);
OUTPUT — CoverageAnalysisResult (structured); SYSTEM PROMPT —
rules/competitor_coverage_rules.md; NO SHARED CONTEXT.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from agents import headless_claude as headless_claude_mod
from agents import prompt_safety

_RULES_PATH = Path(__file__).resolve().parent.parent.parent / "rules" / "competitor_coverage_rules.md"

# opus-5 -> sonnet-5 (2026-09-17, по запросу оператора): разбор паттерна
# конкурентов (формат/тон/факты/пробелы по H2) — структурный анализ готового
# текста конкурентов, не творческая генерация.
DEFAULT_MODEL = "claude-sonnet-5"

_VALID_FORMATS = ("procedure", "options_list", "comparison_table", "short_definition", "scenario", "narrative")


def load_rules_slice() -> str:
    return _RULES_PATH.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Формат ответа
# ---------------------------------------------------------------------------


class CoverageItem(BaseModel):
    model_config = {"extra": "forbid"}

    heading: str = Field(..., description="Дословно наш H2 из входа")
    competitors_covering: int = Field(0, ge=0, description="Сколько конкурентов реально раскрывают эту под-тему")
    leads_with: str = Field("", description="С чего конкуренты начинают ответ (одна фраза-описание, свои слова)")
    format: str = Field(
        "narrative",
        description="Доминирующий формат: procedure|options_list|comparison_table|short_definition|scenario|narrative",
    )
    concrete_facts: list[str] = Field(
        default_factory=list, description="Конкретные факты/числа/шаги, которые приводят конкуренты — своими словами"
    )
    gaps_they_miss: list[str] = Field(
        default_factory=list, description="Чего по теме нет ни у одного конкурента"
    )
    tone: str = Field("", description="Тон подачи у конкурентов (напр. 'прямой, 2-е лицо, императив')")
    approx_word_count: int = Field(0, ge=0, description="Примерный объём такого раздела у конкурентов, слов")


class CoverageAnalysisResult(BaseModel):
    model_config = {"extra": "forbid"}

    items: list[CoverageItem] = Field(default_factory=list, description="Ровно один элемент на каждый H2 из входа, в том же порядке")


# ---------------------------------------------------------------------------
# Клиент — протокол + headless + stub
# ---------------------------------------------------------------------------


class CompetitorCoverageClient(Protocol):
    def analyze_coverage(
        self, *, outline: list[dict], competitors: list[dict], rules: str
    ) -> CoverageAnalysisResult: ...


def _build_user_content(*, outline: list[dict], competitors: list[dict]) -> str:
    outline_block = "\n".join(
        f"- H2 {i + 1}: {o.get('heading')!r} (ось: {o.get('gsc_axis_ref') or '—'}, "
        f"формула: {o.get('formula') or '—'})"
        for i, o in enumerate(outline)
    ) or "(пустой outline)"

    competitors_block = "\n\n---\n\n".join(
        (
            f"[Конкурент: {c.get('competitor_name', '?')} — {c.get('main_url', '?')}]\n"
            "Заголовки (с привязкой к нашей оси, если классификатор её проставил):\n"
            + "\n".join(
                f"  H{h.get('level', 2)} [{h.get('heading_class', '?')}] {h.get('heading_text', '')}"
                + (f"  -> ось: {h['mapped_axis']}" if h.get("mapped_axis") else "")
                for h in (c.get("headings") or [])
            )
            + "\n\nТекст страницы:\n"
            + str(c.get("body_text", ""))[:6000]
        )
        for c in competitors
    ) or "(нет сохранённых страниц конкурентов)"

    return (
        "Наш outline (по каждому H2 верни ровно один элемент items, в этом же порядке):\n"
        + outline_block
        + "\n\nСтраницы конкурентов из топа — разбирай их структуру и тон, дословно "
        "фрагменты длиннее 4-5 слов не переноси:\n\n"
        + prompt_safety.wrap_untrusted(competitors_block, kind="COMPETITOR_PAGES")
    )


def normalize_result(result: CoverageAnalysisResult) -> CoverageAnalysisResult:
    """format вне списка допустимых -> narrative (модель иногда возвращает синоним)."""
    fixed = []
    for it in result.items:
        fmt = it.format if it.format in _VALID_FORMATS else "narrative"
        fixed.append(it if fmt == it.format else it.model_copy(update={"format": fmt}))
    return CoverageAnalysisResult(items=fixed)


class HeadlessCompetitorCoverageClient:
    """CompetitorCoverageClient поверх `claude -p` (headless Claude Code CLI)."""

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium") -> None:
        # effort="medium": чтение прозы конкурентов + раскладка по фиксированному
        # чек-листу — между «классификация» (low) и «открытое исследование» (high).
        self._model = model
        self._effort = effort

    def analyze_coverage(
        self, *, outline: list[dict], competitors: list[dict], rules: str
    ) -> CoverageAnalysisResult:
        result = headless_claude_mod.call_structured(
            system_prompt=rules,
            user_content=_build_user_content(outline=outline, competitors=competitors),
            output_model=CoverageAnalysisResult,
            model=self._model,
            effort=self._effort,
            timeout_s=240.0,
        )
        assert isinstance(result, CoverageAnalysisResult)
        return normalize_result(result)


class StubCompetitorCoverageClient:
    """Детерминированный клиент для тестов."""

    def __init__(self, result: CoverageAnalysisResult | None = None) -> None:
        self.result = result or CoverageAnalysisResult()
        self.calls: list[str] = []

    def analyze_coverage(
        self, *, outline: list[dict], competitors: list[dict], rules: str
    ) -> CoverageAnalysisResult:
        self.calls.append("analyze_coverage")
        return normalize_result(self.result)


# ---------------------------------------------------------------------------
# Рендер брифа для промпта писателя
# ---------------------------------------------------------------------------


def render_coverage_brief(item: dict) -> str:
    """CoverageItem (dict) -> компактный текст-ориентир для build_passage_user_content."""
    if not item:
        return ""
    n = item.get("competitors_covering", 0)
    if not n:
        gaps = item.get("gaps_they_miss") or []
        base = "Эту под-тему конкуренты из топа не раскрывают — у нас шанс закрыть её первыми."
        return base + (" Не раскрыто в т.ч.: " + "; ".join(gaps) if gaps else "")
    parts = [f"покрывают {n} конкурент(а/ов)"]
    if item.get("leads_with"):
        parts.append(f"начинают с: {item['leads_with']}")
    if item.get("format"):
        parts.append(f"доминирующий формат: {item['format']}")
    if item.get("tone"):
        parts.append(f"тон: {item['tone']}")
    if item.get("approx_word_count"):
        parts.append(f"объём ~{item['approx_word_count']} слов")
    lines = ["; ".join(parts) + "."]
    if item.get("concrete_facts"):
        lines.append("Конкретика у конкурентов: " + "; ".join(item["concrete_facts"][:8]) + ".")
    if item.get("gaps_they_miss"):
        lines.append("Чего у них нет (обгони здесь): " + "; ".join(item["gaps_they_miss"][:6]) + ".")
    return "\n".join(lines)
