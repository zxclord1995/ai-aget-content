"""
semantic_gap_agent.py — новая логика GAP Detection (замена жёсткой таксономии
5 типов провалов / фиксированного «ровно 2 H2» из classifier_agent.detect_gaps),
см. обсуждение в сессии 2026-08-17.

Один открытый LLM-вызов вместо чек-листа по категориям: агент реверс-инжинирит,
как поисковый ИИ интерпретирует запрос (сущности/таксономия/интент), и на этой
основе предлагает рекомендуемую H1-H6 структуру страницы, явно помечая
под-интенты, не раскрытые ни одним конкурентом (is_gap). Каждый is_gap-пункт
идёт на ручной апрув человеку ПЕРЕД запуском Block B/C — тот же принцип
человеческого гейта, что уже был у GapH2Proposal.status (PENDING/ACCEPTED/
REJECTED), см. schemas/block_a.schema.py: BlockA11GapMap.

Контракт агента (ТЗ раздел 5), как и у соседей в этом пакете:
  INPUT:  target_query + niche-контекст + GSC-оси + PAA-вопросы + по каждому
          конкуренту — его заголовки (уже классифицированные) и фрагмент тела
          страницы. НЕ живой поиск (--tools "" у headless-вызова, как у всех
          агентов пайплайна) — см. rules/semantic_gap_rules.md.
  OUTPUT: SemanticGapAnalysisResult (structured output)
  SYSTEM PROMPT: rules/semantic_gap_rules.md
  NO SHARED CONTEXT — каждый вызов независим

Честная оговорка: как и весь headless-слой в этом проекте, вживую в этой
сессии прогнан через `claude -p` (см. scripts/run_semantic_gap_betboom.py) —
дата и результат смотри в чекпоинте, не в докстринге (чтобы не протухало).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from agents import headless_claude as headless_claude_mod

_RULES_PATH = Path(__file__).resolve().parent.parent.parent / "rules" / "semantic_gap_rules.md"

DEFAULT_MODEL = "claude-opus-5"


def load_rules_slice() -> str:
    return _RULES_PATH.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Структурированный формат ответа
# ---------------------------------------------------------------------------


class StructureItem(BaseModel):
    model_config = {"extra": "forbid"}

    level: int = Field(..., ge=1, le=6, description="Уровень заголовка H1-H6")
    title: str = Field(..., description="Текст заголовка")
    is_gap: bool = Field(
        False, description="True, если под-интент явно не раскрыт ни одним конкурентом из входных данных"
    )
    gap_reasoning: str | None = Field(
        None, description="Обязательно при is_gap=true: что провалено у конкурентов и что раскрыть у нас"
    )


class SubintentRow(BaseModel):
    """
    П3 SPEC-перестройка legalbet-text (2.2 плана внедрения legalbet-skill):
    карта подинтентов как первичный артефакт — ДО структуры, не после. Этот
    агент уже реверс-инжинирит интент/сущности/таксономию перед тем, как
    предложить structure выше — subintent_inventory формулирует то же самое
    суждение как отдельный список, годный для кодовой сверки покрытия (SIC),
    а не только как обоснование конкретных H1-H6 заголовков.
    """

    model_config = {"extra": "forbid"}

    subintent_id: str = Field(..., description="Короткий стабильный id, напр. 'nужен-ли-код'")
    phrasing: str = Field(..., description="Формулировка на языке пользователя")
    is_core: bool = Field(..., description="Ядро кластера (обязательно закрыть) vs периферия")
    target_magnitude: str = Field(
        ..., description="Один из: fact | freshness | action | intent | tech_link (П2 SPEC, та же таксономия)"
    )


class SemanticGapAnalysisResult(BaseModel):
    model_config = {"extra": "forbid"}

    rationale: str = Field(
        ..., description="Шаги 1 и 2.1/2.3/2.4/2.5 одним текстом с сохранением разделов (без 2.2)"
    )
    structure: list[StructureItem] = Field(..., min_length=1)
    subintent_inventory: list[SubintentRow] = Field(
        default_factory=list, description="П3 SPEC — пусто, если агент не смог выделить подинтенты отдельно от structure"
    )


# ---------------------------------------------------------------------------
# Клиент — протокол + headless-реализация + stub для тестов
# ---------------------------------------------------------------------------


class SemanticGapClient(Protocol):
    def analyze(
        self,
        *,
        target_query: str,
        page_slug: str,
        niche_context: str,
        gsc_axes: list[dict],
        paa_questions: list[str],
        competitors: list[dict],
        rules: str,
    ) -> SemanticGapAnalysisResult: ...


def _build_user_content(
    *,
    target_query: str,
    page_slug: str,
    niche_context: str,
    gsc_axes: list[dict],
    paa_questions: list[str],
    competitors: list[dict],
) -> str:
    axes_block = "\n".join(
        f"- {a.get('axis_name')!r} (impr={a.get('impr_pct')}%, класс={a.get('class_1_4h')})"
        for a in gsc_axes
    ) or "(нет данных по осям)"

    paa_block = "\n".join(f"- {q}" for q in paa_questions) or "(нет данных PAA)"

    competitors_block = "\n\n---\n\n".join(
        (
            f"[Конкурент: {c.get('competitor_name', '?')} — {c.get('main_url', '?')}]\n"
            "Заголовки (H1-H3, SEMANTIC — тематические, STRUCTURAL — служебные "
            "вроде FAQ/Автор/Похожие — не тема):\n"
            + "\n".join(
                f"  {'  ' * (h.get('level', 2) - 1)}H{h.get('level')} [{h.get('heading_class')}] "
                f"{h.get('heading_text')}"
                for h in c.get("headings", [])
            )
            + "\n\nФрагмент текста страницы:\n" + str(c.get("body_text", ""))[:3000]
        )
        for c in competitors
    ) or "(нет сохранённых страниц конкурентов)"

    return (
        f"Страница: {page_slug!r}. Таргетный запрос: {target_query!r}.\n"
        f"Нишевый контекст: {niche_context}\n\n"
        f"Наши GSC-оси (частотные модификаторы хвоста, с долей показов):\n{axes_block}\n\n"
        f"PAA-вопросы по теме:\n{paa_block}\n\n"
        f"Данные по реальным страницам конкурентов из топа (заголовки + фрагмент тела):\n\n"
        f"{competitors_block}\n\n"
        "Отдельно от structure выше — заполни subintent_inventory (П3): инвентарь "
        "подинтентов кластера, каждый с коротким id, формулировкой на языке "
        "пользователя, признаком ядро/периферия (is_core) и целевой магнитудой "
        "(fact/freshness/action/intent/tech_link). Ядро — то, без чего страница "
        "не отвечает на основной запрос; периферия — уместно, но не обязательно. "
        "Не дублируй structure формально пункт-в-пункт — subintent_inventory про "
        "вопросы пользователя, structure про заголовки страницы."
    )


class HeadlessSemanticGapClient:
    """SemanticGapClient-протокол поверх `claude -p` (headless Claude Code CLI)."""

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "high") -> None:
        # effort="high": открытый реверс-инжиниринг интента, не классификация
        # по словарю правил — задача ближе к "открытое исследование", чем у
        # соседних агентов Block A (classify_axes и т.п. используют "low").
        self._model = model
        self._effort = effort

    def analyze(
        self,
        *,
        target_query: str,
        page_slug: str,
        niche_context: str,
        gsc_axes: list[dict],
        paa_questions: list[str],
        competitors: list[dict],
        rules: str,
    ) -> SemanticGapAnalysisResult:
        user_content = _build_user_content(
            target_query=target_query, page_slug=page_slug, niche_context=niche_context,
            gsc_axes=gsc_axes, paa_questions=paa_questions, competitors=competitors,
        )
        result = headless_claude_mod.call_structured(
            system_prompt=rules, user_content=user_content, output_model=SemanticGapAnalysisResult,
            model=self._model, effort=self._effort, timeout_s=240.0,
        )
        assert isinstance(result, SemanticGapAnalysisResult)
        return result


class StubSemanticGapClient:
    """Детерминированный клиент для тестов — тот же паттерн, что StubClassifierClient."""

    def __init__(self, result: SemanticGapAnalysisResult | None = None) -> None:
        self.result = result or SemanticGapAnalysisResult(
            rationale="stub",
            structure=[StructureItem(level=1, title="stub H1", is_gap=False)],
        )
        self.calls: list[str] = []

    def analyze(
        self,
        *,
        target_query: str,
        page_slug: str,
        niche_context: str,
        gsc_axes: list[dict],
        paa_questions: list[str],
        competitors: list[dict],
        rules: str,
    ) -> SemanticGapAnalysisResult:
        self.calls.append("analyze")
        return self.result
