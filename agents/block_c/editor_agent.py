"""
editor_agent.py — финальный «главред»: ОДИН LLM-вызов на всю собранную статью
(title/H1/lead/H2-пассажи в порядке страницы/FAQ/baseline). В отличие от
passage_auditor (видит один пассаж в отрыве от остальных, ТЗ 2.4), редактор
смотрит статью целиком и ловит ровно то, что по определению не видно на уровне
одного пассажа:

  - structural_issues — вывернутый порядок H2, разрыв логики между разделами,
    H2 не на своём месте, отсутствие мостика;
  - redundant_theses  — один тезис, повторённый в нескольких разделах (семантика,
    а не буквальное совпадение шинглов — то, что redundancy.py по коду не ловит);
  - glitches          — оборванные предложения, утёкшие тех-метки/названия правил,
    противоречия чисел/условий между разделами, обращения не по адресу.

Редактор НЕ переписывает — только отчёт (как passage_auditor). Находки уходят в
semantic_warnings гейта C->D. Это дорогой вызов (opus, вся статья в контексте),
поэтому строго один на прогон и опциональный: build_block_c_artifact(editor=None)
полностью пропускает шаг (обратная совместимость).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from agents import headless_claude as headless_claude_mod

_RULES_PATH = Path(__file__).resolve().parent.parent.parent / "rules" / "block_c_rules.md"

# opus-5 -> sonnet-5 (2026-09-17, по запросу оператора): редактор проверяет
# готовую статью на соответствие правилам (findings-список), не пишет текст
# заново — тот же класс задачи, что passage_auditor_agent.py (тоже на sonnet-5).
DEFAULT_MODEL = "claude-sonnet-5"


def load_rules_slice() -> str:
    return _RULES_PATH.read_text(encoding="utf-8")


class RedundantThesis(BaseModel):
    model_config = {"extra": "forbid"}

    thesis: str = Field(..., description="Кратко: какой именно тезис повторяется")
    sections: list[str] = Field(default_factory=list, description="Заголовки разделов, где он встречается")


class EditorReport(BaseModel):
    model_config = {"extra": "forbid"}

    severity: str = Field("ok", description="'ok' | 'minor' | 'major'")
    structural_issues: list[str] = Field(default_factory=list)
    redundant_theses: list[RedundantThesis] = Field(default_factory=list)
    glitches: list[str] = Field(default_factory=list)
    overall_assessment: str = Field("", description="1-3 предложения общего вывода")


class EditorClient(Protocol):
    def review_article(self, *, article_text: str, rules: str) -> EditorReport: ...


_INSTRUCTIONS = (
    "Ниже — ПОЛНЫЙ текст веб-страницы в порядке публикации (заголовок, H1, lead, "
    "H2-пассажи по порядку, FAQ, служебные секции). Прочитай её как выпускающий "
    "редактор и верни структурированный отчёт:\n"
    "1) structural_issues: разделы не на своём месте, вывернутый порядок, разрыв "
    "логики между H2, дубль-H2 по смыслу, отсутствие связок.\n"
    "2) redundant_theses: один и тот же тезис/факт, раскрытый в нескольких разделах "
    "(по смыслу, даже разными словами) — укажи тезис и заголовки разделов.\n"
    "3) glitches: оборванные/бессвязные предложения, утёкшие технические метки "
    "или названия правил/формул, противоречия в числах/суммах/сроках между "
    "разделами, прямое обращение к читателю на 'вы'/'ты' вместо безличной формы "
    "(2.13), императивы (2.15), явные фактические нестыковки.\n"
    "4) severity: 'major', если есть структурная проблема или противоречие фактов; "
    "'minor', если только мелкие повторы/шероховатости; 'ok', если чисто.\n"
    "Не переписывай текст, только диагностируй."
)


def _user_content(article_text: str) -> str:
    return _INSTRUCTIONS + "\n\n===== СТАТЬЯ =====\n\n" + article_text


class AnthropicEditorClient:
    """Реальный клиент. Требует ANTHROPIC_API_KEY. Не проверен вживую (см. classifier_agent.py)."""

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium") -> None:
        import anthropic

        self._client = anthropic.Anthropic()
        self._model = model
        self._effort = effort

    def review_article(self, *, article_text: str, rules: str) -> EditorReport:
        response = self._client.messages.parse(
            model=self._model,
            max_tokens=4096,
            system=rules,
            thinking={"type": "adaptive"},
            output_config={"effort": self._effort},
            messages=[{"role": "user", "content": _user_content(article_text)}],
            output_format=EditorReport,
        )
        if response.parsed_output is None:
            raise RuntimeError(f"Модель не вернула валидный EditorReport: stop_reason={response.stop_reason!r}")
        result = response.parsed_output
        assert isinstance(result, EditorReport)
        return result


class HeadlessEditorClient:
    """EditorClient-протокол поверх `claude -p` (headless Claude Code CLI) — см. agents/headless_claude.py."""

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium") -> None:
        self._model = model
        self._effort = effort

    def review_article(self, *, article_text: str, rules: str) -> EditorReport:
        result = headless_claude_mod.call_structured(
            system_prompt=rules, user_content=_user_content(article_text),
            output_model=EditorReport, model=self._model, effort=self._effort,
            timeout_s=240.0,
        )
        assert isinstance(result, EditorReport)
        return result


class StubEditorClient:
    """Детерминированный клиент для тестов."""

    def __init__(self, report: EditorReport | None = None) -> None:
        self.report = report or EditorReport(severity="ok", overall_assessment="stub")
        self.calls: list[str] = []

    def review_article(self, *, article_text: str, rules: str) -> EditorReport:
        self.calls.append(article_text)
        return self.report
