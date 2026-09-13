"""
LLM-агент Блока B — второй, отдельный вызов ПОСЛЕ skeleton_builder_agent.py.
skeleton_builder решает СТРУКТУРУ (какие H2, в каком порядке, по какой формуле);
этот агент, видя уже готовый Skeleton целиком + весь пул фактов (A.5 PFS) +
все FAQ-кандидаты сразу, решает СОДЕРЖАНИЕ каждой строки — короткий бриф и
назначенное подмножество фактов, — чтобы passage_writer_agent.py (Block C),
который пишет каждый пассаж ИЗОЛИРОВАННО и не видит соседей, не изобретал
одно и то же в разных H2/FAQ независимо друг от друга.

Обнаружено по реальному прогону: 8 из 10 FAQ-вопросов, сгенерированных без
этого шага, отвечали практически одно и то же (шаги регистрации) — потому что
каждый вызов passage_writer выбирал общий пул key_facts/vertex_hints вслепую,
без разметки "кому что". Здесь же FAQ-кандидаты (часто near-duplicate GSC-хвосты)
дополнительно схлопываются по смыслу в meньшее число вопросов.

НЕ переоткрывает структуру: не может добавить/убрать/переименовать H2 — только
приписать content_brief/must_use_facts к уже существующим заголовкам по имени.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from agents import headless_claude as headless_claude_mod

_RULES_PATH = Path(__file__).resolve().parent.parent.parent / "rules" / "block_b_rules.md"

DEFAULT_MODEL = "claude-opus-5"


def load_rules_slice() -> str:
    return _RULES_PATH.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Структурированный формат ответа
# ---------------------------------------------------------------------------


class OutlineRowBrief(BaseModel):
    model_config = {"extra": "forbid"}

    heading: str = Field(..., description="Точное совпадение с heading уже существующей строки Skeleton")
    content_brief: str = Field(
        ..., description="1-3 предложения: о чём именно этот H2, чем отличается от остальных H2/FAQ страницы"
    )
    must_use_facts: list[str] = Field(
        default_factory=list,
        description="Подмножество key_facts, назначенное ИМЕННО этому H2 — не дублировать в других строках, "
        "если факт не требуется по смыслу в двух местах одновременно",
    )


class FaqOutlineEntry(BaseModel):
    model_config = {"extra": "forbid"}

    question: str = Field(..., description="Итоговый FAQ-вопрос — может объединять несколько похожих кандидатов")
    content_brief: str = Field(..., description="Коротко: что в ответе, чем отличается от других FAQ и от content-H2")
    must_use_facts: list[str] = Field(default_factory=list)


class OutlineResult(BaseModel):
    model_config = {"extra": "forbid"}

    row_briefs: list[OutlineRowBrief]
    faq_outline: list[FaqOutlineEntry] = Field(
        default_factory=list, description="Курированный FAQ-план — обычно КОРОЧЕ списка faq_candidate_questions"
    )


# ---------------------------------------------------------------------------
# Клиент — протокол + реальная реализация + stub
# ---------------------------------------------------------------------------


class OutlineBuilderClient(Protocol):
    def build_outline(
        self,
        *,
        skeleton_headings: list[dict],
        key_facts: list[str],
        faq_candidate_questions: list[str],
        rules: str,
    ) -> OutlineResult: ...


def _user_content(
    *, skeleton_headings: list[dict], key_facts: list[str], faq_candidate_questions: list[str]
) -> str:
    return (
        "Ниже — уже готовый Skeleton страницы (заголовки НЕ менять, не добавлять и не убирать) "
        "и весь пул проверенных фактов. Твоя задача — раздать факты по H2 и написать короткий "
        "бриф под каждый, чтобы разные H2/FAQ не отвечали одно и то же.\n\n"
        "Skeleton (heading — gsc_axis_ref — formula):\n"
        + "\n".join(
            f"- {h['heading']!r} — {h.get('gsc_axis_ref')!r} — {h.get('formula')!r}" for h in skeleton_headings
        )
        + "\n\nВесь пул проверенных фактов (A.5 PFS):\n"
        + "\n".join(f"- {f}" for f in key_facts)
        + "\n\nКандидаты FAQ-вопросов (часто near-duplicate GSC/PAA-хвосты, одна и та же "
        "потребность разными словами):\n"
        + "\n".join(f"- {q}" for q in faq_candidate_questions)
        + "\n\nДля каждого H2 из Skeleton: content_brief (1-3 предложения, чем ИМЕННО этот H2 "
        "отличается от соседних — не пересказ заголовка) и must_use_facts (подмножество списка "
        "фактов выше, без повторов между H2, если факт не нужен в двух местах по смыслу). "
        "Для FAQ: схлопни near-duplicate вопросы в меньшее число (оставь один вопрос на "
        "реальную потребность, в самой частотной формулировке), каждому оставшемуся — свой "
        "content_brief и свои facts, не повторяющие уже сказанное в content-H2 выше."
    )


class AnthropicOutlineBuilderClient:
    """Реальный клиент. Требует ANTHROPIC_API_KEY. Не проверен вживую (см. classifier_agent.py)."""

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium") -> None:
        import anthropic

        self._client = anthropic.Anthropic()
        self._model = model
        self._effort = effort

    def build_outline(
        self,
        *,
        skeleton_headings: list[dict],
        key_facts: list[str],
        faq_candidate_questions: list[str],
        rules: str,
    ) -> OutlineResult:
        user_content = _user_content(
            skeleton_headings=skeleton_headings, key_facts=key_facts,
            faq_candidate_questions=faq_candidate_questions,
        )
        response = self._client.messages.parse(
            model=self._model,
            max_tokens=8192,
            system=rules,
            thinking={"type": "adaptive"},
            output_config={"effort": self._effort},
            messages=[{"role": "user", "content": user_content}],
            output_format=OutlineResult,
        )
        if response.parsed_output is None:
            raise RuntimeError(f"Модель не вернула валидный OutlineResult: stop_reason={response.stop_reason!r}")
        result = response.parsed_output
        assert isinstance(result, OutlineResult)
        return result


class HeadlessOutlineBuilderClient:
    """
    OutlineBuilderClient-протокол поверх `claude -p` (headless Claude Code CLI) —
    см. agents/headless_claude.py.
    """

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium") -> None:
        self._model = model
        self._effort = effort

    def build_outline(
        self,
        *,
        skeleton_headings: list[dict],
        key_facts: list[str],
        faq_candidate_questions: list[str],
        rules: str,
    ) -> OutlineResult:
        user_content = _user_content(
            skeleton_headings=skeleton_headings, key_facts=key_facts,
            faq_candidate_questions=faq_candidate_questions,
        )
        result = headless_claude_mod.call_structured(
            system_prompt=rules, user_content=user_content, output_model=OutlineResult,
            model=self._model, effort=self._effort,
        )
        assert isinstance(result, OutlineResult)
        return result


class OpenRouterOutlineBuilderClient:
    """OutlineBuilderClient-протокол поверх OpenRouter — тот же паттерн, что
    skeleton_builder_agent.py:OpenRouterSkeletonBuilderClient."""

    DEFAULT_MODEL = "google/gemini-3-flash-preview"
    _ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
    _MAX_ATTEMPTS = 4
    _BACKOFF_BASE_S = 2.0

    def __init__(self, model: str = DEFAULT_MODEL, api_key: str | None = None, timeout_s: float = 60.0) -> None:
        import os

        self._model = model
        self._api_key = api_key or os.environ.get("OPENROUTER_API_KEY")
        if not self._api_key:
            raise RuntimeError("OPENROUTER_API_KEY не найден ни в аргументе, ни в окружении")
        self._timeout_s = timeout_s

    def build_outline(
        self,
        *,
        skeleton_headings: list[dict],
        key_facts: list[str],
        faq_candidate_questions: list[str],
        rules: str,
    ) -> OutlineResult:
        import json
        import time

        import requests

        user_content = _user_content(
            skeleton_headings=skeleton_headings, key_facts=key_facts,
            faq_candidate_questions=faq_candidate_questions,
        )
        body = {
            "model": self._model,
            "messages": [{"role": "system", "content": rules}, {"role": "user", "content": user_content}],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "OutlineResult", "strict": True, "schema": OutlineResult.model_json_schema()},
            },
        }
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}

        last_exc: Exception | None = None
        for attempt in range(self._MAX_ATTEMPTS):
            try:
                response = requests.post(self._ENDPOINT, headers=headers, json=body, timeout=self._timeout_s)
                if response.status_code == 429 or 500 <= response.status_code < 600:
                    raise requests.exceptions.HTTPError(
                        f"OpenRouter {response.status_code}: {response.text[:500]}", response=response
                    )
                response.raise_for_status()
                content = response.json()["choices"][0]["message"]["content"]
                return OutlineResult.model_validate(json.loads(content))
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout,
                    requests.exceptions.HTTPError, requests.exceptions.ChunkedEncodingError) as exc:
                last_exc = exc
                if attempt == self._MAX_ATTEMPTS - 1:
                    break
                time.sleep(self._BACKOFF_BASE_S * (2 ** attempt))
        raise RuntimeError(f"OpenRouter не ответил после {self._MAX_ATTEMPTS} попыток: {last_exc}") from last_exc


class StubOutlineBuilderClient:
    """Детерминированный клиент для тестов — тот же паттерн, что StubSkeletonBuilderClient."""

    def __init__(self, result: OutlineResult | None = None) -> None:
        self.result = result or OutlineResult(row_briefs=[], faq_outline=[])
        self.calls: int = 0

    def build_outline(self, **kwargs) -> OutlineResult:
        self.calls += 1
        return self.result
