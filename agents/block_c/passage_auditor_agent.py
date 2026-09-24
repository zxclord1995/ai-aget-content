"""
LLM-агент-аудитор (ТЗ 2.4): "генератор и валидатор — разные вызовы модели с
разным system prompt, без общего контекста. Валидатор не должен знать, что он
проверяет собственный вывод." Получает ТОЛЬКО готовый текст пассажа — без
заголовка H2, без формулы, без метаданных о том, кем и как он написан.

Судит СТРОГО то, что не сводится к счёту (иначе — counters.py, ТЗ 2.5):
  - hook_quality  — обещает ли второе предложение что-то, чего нет в первом
                     (2.3). Присутствие ВТОРОГО ПРЕДЛОЖЕНИЯ вообще — countable,
                     это делает counters.py; здесь только "работает ли как hook".
  - naturalness   — [R] Naturalness Checks (расширение 5.1i+): не читается ли
                     текст спамно/канцелярски, независимо от формальной плотности
                     ключей (ту density считает counters.py).
  - antifake_construction — если в тексте есть антифейк-маркер (2.6c), к какой
                     из 2 допустимых конструкций (А/Б, правило 2.6d) он относится,
                     или он использует запрещённый паттерн (ссылка на статистику
                     запросов, называние стороннего канала).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from agents import headless_claude as headless_claude_mod

_RULES_PATH = Path(__file__).resolve().parent.parent.parent / "rules" / "block_c_rules.md"

# opus-5 -> sonnet-5 (2026-09-17, по запросу оператора): аудитор оценивает уже
# написанный текст по конкретным чек-пунктам (hook/naturalness/antifake-маркер)
# — классификация готового текста, не генерация нового — тот же класс риска,
# что triplet_generator_agent.py (уже на sonnet-5).
DEFAULT_MODEL = "claude-sonnet-5"


def load_rules_slice() -> str:
    return _RULES_PATH.read_text(encoding="utf-8")


class SemanticAuditResult(BaseModel):
    model_config = {"extra": "forbid"}

    hook_present: bool = Field(..., description="Есть ли предложение-hook после atomic answer")
    hook_quality_ok: bool = Field(
        False, description="Hook реально обещает что-то новое (сравнение/оговорку/пример), не просто есть"
    )
    naturalness_ok: bool = Field(..., description="[R] Naturalness: не спамно, не канцелярски")
    naturalness_issues: list[str] = Field(default_factory=list, description="Конкретные проблемы стиля, если есть")
    contains_antifake_marker: bool = Field(False)
    antifake_construction: str | None = Field(
        None,
        description="'A_historical_reference' | 'B_mechanism_explanation' | 'invalid' — если "
        "contains_antifake_marker=True, иначе null",
    )
    antifake_violation_reason: str | None = Field(
        None, description="Если antifake_construction='invalid' — почему (ссылка на статистику/канал/и т.д.)"
    )


class PassageAuditItem(BaseModel):
    model_config = {"extra": "forbid"}

    index: int = Field(..., description="Номер пассажа из заголовка === ПАССАЖ #N ===")
    result: SemanticAuditResult


class BatchSemanticAuditResult(BaseModel):
    model_config = {"extra": "forbid"}

    items: list[PassageAuditItem] = Field(
        default_factory=list, description="Ровно один элемент на каждый входной пассаж"
    )


# Сколько пассажей класть в один batch-вызов аудитора. Аудит по чек-листу
# (hook/naturalness/antifake) хорошо переносит групповую обработку, а один вызов
# на пассаж заново оплачивает system-промпт (block_c_rules.md) + схему на КАЖДЫЙ
# из ~19 пассажей страницы. 8 — компромисс между экономией вызовов и риском, что
# модель начнёт путать пассажи в одном ответе.
_BATCH_SIZE = 8

_CRITERIA = (
    "Оцени его по критериям hook (2.3), naturalness ([R], 5.1i+) и, "
    "если есть антифейк-утверждение, по конструкции (2.6d). В naturalness_issues "
    "также отмечай: абзацы с более чем 2 темами (2.9), предложения после первого, "
    "по ритму/сложности неотличимые от atomic answer (2.11), парцелляцию — рубленые "
    "фразы-обрывки (2.16), сравнение с конкурентом через его недостатки вместо факта "
    "о нашем объекте (2.12), неотсортированные списки/таблицы (2.10, 2.4), таблицы "
    "шире 5 столбцов или длиннее 7 строк (2.4), прямое обращение к читателю на "
    "'вы'/'ты' вместо безличной формы (2.13), оценочные слова без факта рядом или "
    "эмоциональные штампы (2.14), приказной тон/императив в любом месте текста, "
    "включая пошаговые инструкции — исключений больше нет (2.15)"
)


def _single_user_content(passage_text: str) -> str:
    return (
        "Ниже — готовый текст пассажа веб-страницы. Ты НЕ знаешь, кто и как его "
        "написал. " + _CRITERIA + ":\n\n" + passage_text
    )


def _batch_user_content(passages: list[str]) -> str:
    blocks = "\n\n".join(f"=== ПАССАЖ #{i} ===\n{t}" for i, t in enumerate(passages))
    return (
        "Ниже — несколько готовых пассажей одной веб-страницы, каждый под своим "
        "номером (#0, #1, …). Ты НЕ знаешь, кто и как их написал. Для КАЖДОГО "
        "пассажа по отдельности: " + _CRITERIA + ".\n\n"
        "Верни ровно один элемент items на каждый пассаж; поле index — номер "
        "пассажа из его заголовка (=== ПАССАЖ #N ===).\n\n" + blocks
    )


class PassageAuditorClient(Protocol):
    def audit_passage(self, *, passage_text: str, rules: str) -> SemanticAuditResult: ...

    def audit_passages(self, *, passages: list[str], rules: str) -> list[SemanticAuditResult]: ...


class AnthropicPassageAuditorClient:
    """Реальный клиент. Требует ANTHROPIC_API_KEY. Не проверен вживую (см. classifier_agent.py)."""

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "low") -> None:
        import anthropic

        self._client = anthropic.Anthropic()
        self._model = model
        self._effort = effort  # аудит по чек-листу — ближе к классификации, чем к генерации

    def audit_passage(self, *, passage_text: str, rules: str) -> SemanticAuditResult:
        response = self._client.messages.parse(
            model=self._model,
            max_tokens=1536,
            system=rules,
            thinking={"type": "disabled"},
            output_config={"effort": self._effort},
            messages=[{"role": "user", "content": _single_user_content(passage_text)}],
            output_format=SemanticAuditResult,
        )
        if response.parsed_output is None:
            raise RuntimeError(
                f"Модель не вернула валидный SemanticAuditResult: stop_reason={response.stop_reason!r}"
            )
        result = response.parsed_output
        assert isinstance(result, SemanticAuditResult)
        return result

    def audit_passages(self, *, passages: list[str], rules: str) -> list[SemanticAuditResult]:
        out: list[SemanticAuditResult] = []
        for start in range(0, len(passages), _BATCH_SIZE):
            chunk = passages[start : start + _BATCH_SIZE]
            if len(chunk) <= 1:
                out.extend(self.audit_passage(passage_text=t, rules=rules) for t in chunk)
                continue
            response = self._client.messages.parse(
                model=self._model,
                max_tokens=min(8192, 1200 * len(chunk) + 512),
                system=rules,
                thinking={"type": "disabled"},
                output_config={"effort": self._effort},
                messages=[{"role": "user", "content": _batch_user_content(chunk)}],
                output_format=BatchSemanticAuditResult,
            )
            batch = response.parsed_output
            by_index = {it.index: it.result for it in batch.items} if batch else {}
            out.extend(
                by_index[i] if i in by_index else self.audit_passage(passage_text=t, rules=rules)
                for i, t in enumerate(chunk)
            )
        return out


class HeadlessPassageAuditorClient:
    """
    PassageAuditorClient-протокол поверх `claude -p` (headless Claude Code CLI) —
    см. agents/headless_claude.py.
    """

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "low") -> None:
        self._model = model
        self._effort = effort

    def audit_passage(self, *, passage_text: str, rules: str) -> SemanticAuditResult:
        result = headless_claude_mod.call_structured(
            system_prompt=rules, user_content=_single_user_content(passage_text),
            output_model=SemanticAuditResult, model=self._model, effort=self._effort,
        )
        assert isinstance(result, SemanticAuditResult)
        return result

    def audit_passages(self, *, passages: list[str], rules: str) -> list[SemanticAuditResult]:
        """
        Один `claude -p` на группу до _BATCH_SIZE пассажей вместо вызова на каждый.
        Пропущенный/невалидный index из batch-ответа добирается одиночным вызовом,
        так что длина результата всегда равна длине passages.
        """
        out: list[SemanticAuditResult] = []
        for start in range(0, len(passages), _BATCH_SIZE):
            chunk = passages[start : start + _BATCH_SIZE]
            if len(chunk) <= 1:
                out.extend(self.audit_passage(passage_text=t, rules=rules) for t in chunk)
                continue
            batch = headless_claude_mod.call_structured(
                system_prompt=rules, user_content=_batch_user_content(chunk),
                output_model=BatchSemanticAuditResult, model=self._model, effort=self._effort,
            )
            assert isinstance(batch, BatchSemanticAuditResult)
            by_index = {it.index: it.result for it in batch.items}
            out.extend(
                by_index[i] if i in by_index else self.audit_passage(passage_text=t, rules=rules)
                for i, t in enumerate(chunk)
            )
        return out


class StubPassageAuditorClient:
    """Детерминированный клиент для тестов — тот же паттерн, что StubClassifierClient."""

    def __init__(
        self,
        default_result: SemanticAuditResult | None = None,
        result_by_text: dict[str, SemanticAuditResult] | None = None,
    ) -> None:
        self.default_result = default_result or SemanticAuditResult(hook_present=False, naturalness_ok=True)
        self.result_by_text = result_by_text or {}
        self.calls: list[str] = []

    def audit_passage(self, *, passage_text: str, rules: str) -> SemanticAuditResult:
        self.calls.append(passage_text)
        return self.result_by_text.get(passage_text, self.default_result)

    def audit_passages(self, *, passages: list[str], rules: str) -> list[SemanticAuditResult]:
        return [self.audit_passage(passage_text=t, rules=rules) for t in passages]
