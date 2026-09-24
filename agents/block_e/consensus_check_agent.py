"""
LLM-агент: Consensus Check (правило 9.6/9.6b) — ЕДИНСТВЕННЫЙ LLM-вызов Блока E.
Сравнивает наши ключевые факты с формулировками конкурентов (body_text из A.6 CSM,
собранный на Этапе 6) и, для фактов вне консенсуса, размечает риск по 4 уровням.

Получает ТОЛЬКО факт + сырые тексты конкурентов — не знает, откуда взят факт на
нашей странице и как он был написан (тот же принцип разделения контекста, что
passage_auditor_agent.py, ТЗ 2.4). Решение "блокирует ли публикацию" — код
(ConsensusCheckRow.blocks_publication в schemas/block_e.schema.py), не сама модель:
модель только классифицирует risk_level, порог блокировки — HIGH — задан в схеме.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from agents import headless_claude as headless_claude_mod

_RULES_PATH = Path(__file__).resolve().parent.parent.parent / "rules" / "block_e_rules.md"

# opus-5 -> sonnet-5 (2026-09-17, по запросу оператора): сверка факта с
# текстами конкурентов (совпадает/не совпадает + risk) — верификация, тот же
# класс задачи, что hallucination_audit решает кодом, а не более сложное
# творческое решение.
DEFAULT_MODEL = "claude-sonnet-5"


def load_rules_slice() -> str:
    return _RULES_PATH.read_text(encoding="utf-8")


class ConsensusFactDraft(BaseModel):
    model_config = {"extra": "forbid"}

    fact: str = Field(..., description="Формулировка факта, как на нашей странице")
    occurrences_in_top10: int = Field(..., ge=0, description="В скольких из переданных текстов конкурентов встречается похожий факт")
    verdict: str = Field(..., description="full_consensus|partial_consensus|outside_consensus")
    risk_level: str | None = Field(
        None, description="Только для outside_consensus: 'уникальное_TRUST'|'низкий'|'средний'|'высокий'"
    )
    action: str = Field(..., description="Что делать с фактом перед публикацией")
    reasoning: str = Field(..., description="Почему такой вердикт/риск — 1-2 предложения")


class ConsensusCheckBatch(BaseModel):
    model_config = {"extra": "forbid"}

    facts: list[ConsensusFactDraft] = Field(..., min_length=1)


class ConsensusCheckClient(Protocol):
    def check_facts(self, *, facts: list[str], competitor_body_texts: list[str], rules: str) -> ConsensusCheckBatch: ...


class AnthropicConsensusCheckClient:
    """Реальный клиент. Требует ANTHROPIC_API_KEY. Не проверен вживую (см. classifier_agent.py)."""

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium") -> None:
        import anthropic

        self._client = anthropic.Anthropic()
        self._model = model
        self._effort = effort

    def check_facts(self, *, facts: list[str], competitor_body_texts: list[str], rules: str) -> ConsensusCheckBatch:
        competitors_block = "\n\n---\n\n".join(
            f"[Конкурент {i+1}]\n{body[:4000]}" for i, body in enumerate(competitor_body_texts)
        )
        user_content = (
            "Ключевые факты нашей страницы (числа/даты/суммы/условия/сроки):\n"
            + "\n".join(f"- {f}" for f in facts)
            + f"\n\nТексты топ-конкурентов по тому же запросу:\n{competitors_block}\n\n"
            "Для каждого факта: сверь с формулировками конкурентов (verdict), и если "
            "outside_consensus — размести risk_level по 4-уровневой шкале 9.6b."
        )
        response = self._client.messages.parse(
            model=self._model,
            max_tokens=4096,
            system=rules,
            thinking={"type": "adaptive"},
            output_config={"effort": self._effort},
            messages=[{"role": "user", "content": user_content}],
            output_format=ConsensusCheckBatch,
        )
        if response.parsed_output is None:
            raise RuntimeError(f"Модель не вернула валидный ConsensusCheckBatch: stop_reason={response.stop_reason!r}")
        result = response.parsed_output
        assert isinstance(result, ConsensusCheckBatch)
        return result


class HeadlessConsensusCheckClient:
    """
    ConsensusCheckClient-протокол поверх `claude -p` (headless Claude Code CLI)
    — см. agents/headless_claude.py.
    """

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium") -> None:
        self._model = model
        self._effort = effort

    def check_facts(self, *, facts: list[str], competitor_body_texts: list[str], rules: str) -> ConsensusCheckBatch:
        competitors_block = "\n\n---\n\n".join(
            f"[Конкурент {i+1}]\n{body[:4000]}" for i, body in enumerate(competitor_body_texts)
        )
        user_content = (
            "Ключевые факты нашей страницы (числа/даты/суммы/условия/сроки):\n"
            + "\n".join(f"- {f}" for f in facts)
            + f"\n\nТексты топ-конкурентов по тому же запросу:\n{competitors_block}\n\n"
            "Для каждого факта: сверь с формулировками конкурентов (verdict), и если "
            "outside_consensus — размести risk_level по 4-уровневой шкале 9.6b."
        )
        result = headless_claude_mod.call_structured(
            system_prompt=rules, user_content=user_content, output_model=ConsensusCheckBatch,
            model=self._model, effort=self._effort,
        )
        assert isinstance(result, ConsensusCheckBatch)
        return result


class StubConsensusCheckClient:
    """Детерминированный клиент для тестов — тот же паттерн, что StubPassageAuditorClient."""

    def __init__(self, batch: ConsensusCheckBatch | None = None) -> None:
        self.batch = batch or ConsensusCheckBatch(
            facts=[
                ConsensusFactDraft(
                    fact="x", occurrences_in_top10=0, verdict="full_consensus",
                    action="Оставить", reasoning="",
                )
            ]
        )
        self.calls = 0

    def check_facts(self, **kwargs) -> ConsensusCheckBatch:
        self.calls += 1
        return self.batch
