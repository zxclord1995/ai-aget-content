"""
LLM-агент: генерация ТОЛЬКО первого предложения страницы (правило 2.1). Отдельный
system prompt и отдельный вызов от passage_writer_agent.py и passage_auditor_agent.py
(ТЗ 2.4 — генератор и валидатор разных вызовов, без общего контекста).

Effort — умеренный ("medium"), не "low": ТЗ раздел 5 требует "умеренная
температура (0.5-0.7) для творческих шагов (lead, hook)" — текущие модели не
принимают temperature (см. classifier_agent.py), поэтому lead/hook получают
effort="medium" вместо "low" у чисто классификационных задач Блока A/B.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from agents import headless_claude as headless_claude_mod

_RULES_PATH = Path(__file__).resolve().parent.parent.parent / "rules" / "block_c_rules.md"

# opus-5 -> sonnet-5 (2026-09-17, по прямому запросу оператора — довести
# тиринг до конца, см. соседние skeleton_builder_agent.py/passage_auditor_agent.py/
# editor_agent.py/competitor_coverage_agent.py/consensus_check_agent.py, тоже на
# sonnet-5). Единственная задача файла, которая творчески пишет пользователю
# видимый текст (Title/H1/Meta/лид), а не классифицирует готовый — решение
# понизить принято оператором без отдельного A/B (в отличие от passage_writer,
# см. DEFAULT_OPENROUTER_MODEL в passage_writer_agent.py), стоит присматривать
# за качеством лидов на следующих прогонах и откатить одной строкой, если
# просядёт.
DEFAULT_MODEL = "claude-sonnet-5"


def load_rules_slice() -> str:
    return _RULES_PATH.read_text(encoding="utf-8")


class LeadDraft(BaseModel):
    model_config = {"extra": "forbid"}

    text: str = Field(..., description="Первое предложение страницы, формула 2.1")
    numbers_count: int = Field(..., description="Сколько числовых фактов включено")
    brands_count: int = Field(..., description="Сколько брендов упомянуто")
    title_draft: str = Field(
        ..., description="Формула 4.1e: [запрос буквально]+[число]+[расширение]+[время]. Черновик — "
        "точную длину 60-70 симв. гарантирует counters.fit_title_length() в pipeline.py, не сама модель."
    )
    h1_draft: str = Field(..., description="H1 — не дублирует Title 1-в-1 (4.1b)")
    meta_description_draft: str = Field(
        ..., description="Черновик меты; точную длину 140-160 симв. гарантирует pipeline.py, не модель."
    )


class LeadWriterClient(Protocol):
    def write_lead(
        self,
        *,
        main_entity: str,
        target_query: str,
        main_axis_name: str | None,
        main_axis_keywords: list[str],
        key_facts: list[str],
        brands: list[str],
        rules: str,
    ) -> LeadDraft: ...


class AnthropicLeadWriterClient:
    """Реальный клиент. Требует ANTHROPIC_API_KEY. Не проверен вживую (см. classifier_agent.py)."""

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium") -> None:
        import anthropic

        self._client = anthropic.Anthropic()
        self._model = model
        self._effort = effort

    def write_lead(
        self,
        *,
        main_entity: str,
        target_query: str,
        main_axis_name: str | None,
        main_axis_keywords: list[str],
        key_facts: list[str],
        brands: list[str],
        rules: str,
    ) -> LeadDraft:
        user_content = (
            f"Главная сущность: {main_entity!r}. Главный запрос: {target_query!r}.\n"
            f"Главная GSC-ось (>=30% impr, обязателен BM25TP-якорь в lead): "
            f"{main_axis_name!r}, осевые слова: {main_axis_keywords}.\n"
            f"Проверенные факты (используй только их, не выдумывай числа):\n"
            + "\n".join(f"- {f}" for f in key_facts)
            + f"\nБренды, которые можно упомянуть, если это естественно по смыслу "
            f"(НЕ обязательный список — не перечисляй их просто чтобы перечислить): {brands}.\n\n"
            "Напиши lead по формуле 2.1: [сущность+время] + [различающий факт с числом] "
            "+ [альтернатива/исключение]. Одно плотное предложение или два коротких. "
            "Длина всего лида — не больше 45-60 слов (редполитика). Безличная форма, "
            "без обращения на 'вы'/'ты', без эмоциональных штампов (2.13-2.14). "
            "Осторожно с числом операторов/букмекеров: если среди фактов есть счёт 'N "
            "лицензированных операторов' — это счёт ПО ВСЕЙ ОТРАСЛИ, не по тому, сколько "
            "из них реально относится к теме этой страницы (2026-09-26, реальный прогон: "
            "Title заявил '17 букмекеров', а по факту на странице раскрыто 10-11) — не "
            "используй этот общий счёт как число в Title/H1, если он не подтверждён явно "
            "как относящийся именно к теме страницы."
        )
        response = self._client.messages.parse(
            model=self._model,
            max_tokens=1024,
            system=rules,
            thinking={"type": "adaptive"},
            output_config={"effort": self._effort},
            messages=[{"role": "user", "content": user_content}],
            output_format=LeadDraft,
        )
        if response.parsed_output is None:
            raise RuntimeError(f"Модель не вернула валидный LeadDraft: stop_reason={response.stop_reason!r}")
        result = response.parsed_output
        assert isinstance(result, LeadDraft)
        return result


class HeadlessLeadWriterClient:
    """
    LeadWriterClient-протокол поверх `claude -p` (headless Claude Code CLI) —
    см. agents/headless_claude.py. Та же user_content-формулировка, что у
    AnthropicLeadWriterClient, намеренно не обобщена в общий метод (см. тот же
    комментарий в classifier_agent.HeadlessClassifierClient).
    """

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium") -> None:
        self._model = model
        self._effort = effort

    def write_lead(
        self,
        *,
        main_entity: str,
        target_query: str,
        main_axis_name: str | None,
        main_axis_keywords: list[str],
        key_facts: list[str],
        brands: list[str],
        rules: str,
    ) -> LeadDraft:
        user_content = (
            f"Главная сущность: {main_entity!r}. Главный запрос: {target_query!r}.\n"
            f"Главная GSC-ось (>=30% impr, обязателен BM25TP-якорь в lead): "
            f"{main_axis_name!r}, осевые слова: {main_axis_keywords}.\n"
            f"Проверенные факты (используй только их, не выдумывай числа):\n"
            + "\n".join(f"- {f}" for f in key_facts)
            + f"\nБренды, которые можно упомянуть, если это естественно по смыслу "
            f"(НЕ обязательный список — не перечисляй их просто чтобы перечислить): {brands}.\n\n"
            "Напиши lead по формуле 2.1: [сущность+время] + [различающий факт с числом] "
            "+ [альтернатива/исключение]. Одно плотное предложение или два коротких. "
            "Длина всего лида — не больше 45-60 слов (редполитика). Безличная форма, "
            "без обращения на 'вы'/'ты', без эмоциональных штампов (2.13-2.14). "
            "Осторожно с числом операторов/букмекеров: если среди фактов есть счёт 'N "
            "лицензированных операторов' — это счёт ПО ВСЕЙ ОТРАСЛИ, не по тому, сколько "
            "из них реально относится к теме этой страницы (2026-09-26, реальный прогон: "
            "Title заявил '17 букмекеров', а по факту на странице раскрыто 10-11) — не "
            "используй этот общий счёт как число в Title/H1, если он не подтверждён явно "
            "как относящийся именно к теме страницы."
        )
        result = headless_claude_mod.call_structured(
            system_prompt=rules, user_content=user_content, output_model=LeadDraft,
            model=self._model, effort=self._effort,
        )
        assert isinstance(result, LeadDraft)
        return result


class StubLeadWriterClient:
    """Детерминированный клиент для тестов — тот же паттерн, что StubClassifierClient."""

    def __init__(self, draft: LeadDraft | None = None) -> None:
        self.draft = draft or LeadDraft(
            text="", numbers_count=0, brands_count=0, title_draft="", h1_draft="", meta_description_draft=""
        )
        self.calls = 0

    def write_lead(self, **kwargs) -> LeadDraft:
        self.calls += 1
        return self.draft
