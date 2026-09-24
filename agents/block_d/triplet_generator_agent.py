"""
LLM-агент: генерация 2-4 триплетов S-P-O для ОДНОГО H2/пассажа за вызов (правило
3.1). Отдельный system prompt, отдельный вызов на каждый content-H2 — без контекста
других H2 (тот же принцип, что passage_writer_agent.py, ТЗ 2.4).

НЕ отдаёт: Verified_Source (3.11 — против PFS, код, hallucination_audit.py),
Status (3.10 — по PS, код), Mention Channels (3.5 — буквальный поиск по уже
собранным текстам, код, mention_channels.py), MID/KG Category (нужен живой
Google KG Search API — не доступен в этой среде, остаются None), predicate
НЕ валидируется здесь — модель может вернуть слово вне контролируемого словаря,
это ловит predicate_validator.py (код) после генерации, не сама модель.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from agents import headless_claude as headless_claude_mod

_RULES_PATH = Path(__file__).resolve().parent.parent.parent / "rules" / "block_d_rules.md"

DEFAULT_MODEL = "claude-sonnet-5"  # тиринг моделей: извлечение триплетов из уже написанного текста
# по контролируемому словарю предикатов (3.6) — структурная экстракция, не сочинение текста
# "на вкус" (тот текст уже написан passage_writer_agent'ом на opus). Поднять точечным override,
# если на проекте вырастет доля hallucination_audit UNVERIFIED сверх обычных ~85-95%.


def load_rules_slice() -> str:
    return _RULES_PATH.read_text(encoding="utf-8")


class TripletDraft(BaseModel):
    model_config = {"extra": "forbid"}

    subject: str = Field(..., description="Subject триплета (полное noun phrase)")
    canonical_entity: str = Field(..., description="Каноничная форма сущности Subject")
    predicate: str = Field(..., description="Из контролируемого словаря 3.6 — можно с пробелами, код нормализует")
    object: str = Field(..., description="Object триплета (полное noun phrase)")
    triplet_type: str = Field(
        ..., description="DEFINITION|PROPERTY|MECHANICS|CONSTRAINT|CLASSIFICATION|DIFFERENTIATION|TRUST|COMPOUND|NEGATIVE"
    )
    ps: int = Field(..., ge=1, le=10, description="Importance for topic")
    entity_confidence: int = Field(..., ge=1, le=10)
    mention_confidence: int = Field(..., ge=1, le=10)
    sentiment_polarity: str = Field(..., description="positive|neutral|negative|cautionary")
    ud_pattern: str = Field(..., description='UD-шаблон, напр. "nsubj + cop + root"')
    expected_case: str | None = Field(None, description="nominative|genitive|dative|accusative|instrumental|prepositional")
    best_realization_form: str = Field(..., description="Конкретная реализация триплета в тексте пассажа")
    provenance_text_span: str = Field(..., description="Буквальный кусок текста пассажа, из которого извлечён триплет")
    is_compound: bool = False
    compound_components: list[str] | None = None


class TripletDraftBatch(BaseModel):
    model_config = {"extra": "forbid"}

    triplets: list[TripletDraft] = Field(..., min_length=2, max_length=4)


class PassageTripletBatch(BaseModel):
    model_config = {"extra": "forbid"}

    index: int = Field(..., description="Номер пассажа из заголовка === ПАССАЖ #N ===")
    triplets: list[TripletDraft] = Field(..., min_length=2, max_length=4)


class MultiPassageTripletBatch(BaseModel):
    model_config = {"extra": "forbid"}

    items: list[PassageTripletBatch] = Field(
        default_factory=list, description="Ровно один элемент на каждый входной пассаж"
    )


# Сколько пассажей класть в один batch-вызов generate_triplets_batch. Раньше
# generate_triplets вызывался ПО ОДНОМУ на каждый content-H2 (~14 вызовов на
# страницу этого прогона, самая дорогая по числу вызовов часть блока D) — тот же
# приём батчинга, что уже даёт passage_auditor_agent.py (см. его _BATCH_SIZE).
# 4, не 8 (как у аудитора): у триплета ~12 полей x 2-4 триплета на пассаж —
# батч аудитора столько же пассажей выдал бы слишком длинный ответ за раз.
_BATCH_SIZE = 4


def _batch_user_content(items: list[dict], main_entity: str) -> str:
    blocks = "\n\n".join(
        f"=== ПАССАЖ #{i} ===\nH2: {it['heading']!r}\n{it['passage_text']}"
        for i, it in enumerate(items)
    )
    return (
        f"Главная сущность страницы: {main_entity!r}. Ниже — несколько пассажей одной "
        "страницы, каждый под своим номером (#0, #1, …). Для КАЖДОГО пассажа по "
        "отдельности извлеки 2-4 триплета <Subject — Predicate — Object> ТОЛЬКО из "
        "текста ЭТОГО пассажа (не смешивай факты между пассажами). Predicate — из "
        "контролируемого словаря 3.6. UD Pattern и Expected Case — по правилам 3.6. "
        "Provenance Text Span — буквальная цитата из текста ЭТОГО пассажа.\n\n"
        "Верни ровно один элемент items на каждый пассаж; поле index — номер пассажа "
        "из его заголовка (=== ПАССАЖ #N ===).\n\n" + blocks
    )


class TripletGeneratorClient(Protocol):
    def generate_triplets(
        self, *, heading: str, passage_text: str, main_entity: str, rules: str
    ) -> TripletDraftBatch: ...

    def generate_triplets_batch(
        self, *, items: list[dict], main_entity: str, rules: str
    ) -> list[TripletDraftBatch]:
        """
        items — [{"heading": str, "passage_text": str}, ...]. Возвращает список той же
        длины и порядка, что items. Опциональная возможность протокола (ТЗ не требует
        от каждого клиента её реализовывать) — agents/block_d/pipeline.py проверяет
        hasattr(...) перед использованием и падает обратно на generate_triplets по
        одному, если клиент её не даёт (обратная совместимость со старыми клиентами/
        обёртками — напр. _QaRetryingTripletGeneratorClient в
        scripts/run_end_to_end_legalbet_bookmakers_hub.py, которая оборачивает только
        одиночный метод)."""
        ...


class AnthropicTripletGeneratorClient:
    """Реальный клиент. Требует ANTHROPIC_API_KEY. Не проверен вживую (см. classifier_agent.py)."""

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium") -> None:
        import anthropic

        self._client = anthropic.Anthropic()
        self._model = model
        self._effort = effort

    def generate_triplets(
        self, *, heading: str, passage_text: str, main_entity: str, rules: str
    ) -> TripletDraftBatch:
        user_content = (
            f"H2: {heading!r}. Главная сущность страницы: {main_entity!r}.\n"
            f"Текст пассажа (единственный источник фактов — не выдумывай ничего сверх него):\n"
            f"{passage_text}\n\n"
            "Извлеки 2-4 триплета <Subject — Predicate — Object> из этого текста. "
            "Predicate — из контролируемого словаря 3.6. UD Pattern и Expected Case — "
            "по правилам 3.6. Provenance Text Span — буквальная цитата из текста пассажа."
        )
        response = self._client.messages.parse(
            model=self._model,
            max_tokens=2048,
            system=rules,
            thinking={"type": "adaptive"},
            output_config={"effort": self._effort},
            messages=[{"role": "user", "content": user_content}],
            output_format=TripletDraftBatch,
        )
        if response.parsed_output is None:
            raise RuntimeError(f"Модель не вернула валидный TripletDraftBatch: stop_reason={response.stop_reason!r}")
        result = response.parsed_output
        assert isinstance(result, TripletDraftBatch)
        return result


class HeadlessTripletGeneratorClient:
    """
    TripletGeneratorClient-протокол поверх `claude -p` (headless Claude Code CLI)
    — см. agents/headless_claude.py.
    """

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium") -> None:
        self._model = model
        self._effort = effort

    def generate_triplets(
        self, *, heading: str, passage_text: str, main_entity: str, rules: str
    ) -> TripletDraftBatch:
        user_content = (
            f"H2: {heading!r}. Главная сущность страницы: {main_entity!r}.\n"
            f"Текст пассажа (единственный источник фактов — не выдумывай ничего сверх него):\n"
            f"{passage_text}\n\n"
            "Извлеки 2-4 триплета <Subject — Predicate — Object> из этого текста. "
            "Predicate — из контролируемого словаря 3.6. UD Pattern и Expected Case — "
            "по правилам 3.6. Provenance Text Span — буквальная цитата из текста пассажа."
        )
        result = headless_claude_mod.call_structured(
            system_prompt=rules, user_content=user_content, output_model=TripletDraftBatch,
            model=self._model, effort=self._effort,
        )
        assert isinstance(result, TripletDraftBatch)
        return result

    def generate_triplets_batch(
        self, *, items: list[dict], main_entity: str, rules: str
    ) -> list[TripletDraftBatch]:
        """
        Один `claude -p` на группу до _BATCH_SIZE пассажей вместо вызова на каждый —
        та же экономия, что passage_auditor_agent.py:audit_passages. Пропущенный/
        невалидный index из batch-ответа добирается одиночным generate_triplets, так
        что длина результата всегда равна длине items.
        """
        out: list[TripletDraftBatch] = []
        for start in range(0, len(items), _BATCH_SIZE):
            chunk = items[start : start + _BATCH_SIZE]
            if len(chunk) <= 1:
                out.extend(
                    self.generate_triplets(
                        heading=it["heading"], passage_text=it["passage_text"],
                        main_entity=main_entity, rules=rules,
                    )
                    for it in chunk
                )
                continue
            batch = headless_claude_mod.call_structured(
                system_prompt=rules, user_content=_batch_user_content(chunk, main_entity),
                output_model=MultiPassageTripletBatch, model=self._model, effort=self._effort,
                timeout_s=240.0,
            )
            assert isinstance(batch, MultiPassageTripletBatch)
            by_index = {it.index: TripletDraftBatch(triplets=it.triplets) for it in batch.items}
            out.extend(
                by_index[i] if i in by_index else self.generate_triplets(
                    heading=it["heading"], passage_text=it["passage_text"],
                    main_entity=main_entity, rules=rules,
                )
                for i, it in enumerate(chunk)
            )
        return out


class StubTripletGeneratorClient:
    """Детерминированный клиент для тестов — тот же паттерн, что StubPassageWriterClient."""

    def __init__(
        self,
        default_batch: TripletDraftBatch | None = None,
        batch_by_heading: dict[str, TripletDraftBatch] | None = None,
    ) -> None:
        self.default_batch = default_batch or TripletDraftBatch(
            triplets=[
                TripletDraft(
                    subject="x", canonical_entity="x", predicate="является", object="y",
                    triplet_type="PROPERTY", ps=5, entity_confidence=5, mention_confidence=5,
                    sentiment_polarity="neutral", ud_pattern="nsubj + cop + root",
                    best_realization_form="x является y", provenance_text_span="",
                ),
                TripletDraft(
                    subject="x", canonical_entity="x", predicate="имеет", object="z",
                    triplet_type="PROPERTY", ps=5, entity_confidence=5, mention_confidence=5,
                    sentiment_polarity="neutral", ud_pattern="nsubj + obj",
                    best_realization_form="x имеет z", provenance_text_span="",
                ),
            ]
        )
        self.batch_by_heading = batch_by_heading or {}
        self.calls: list[str] = []

    def generate_triplets(self, *, heading: str, **kwargs) -> TripletDraftBatch:
        self.calls.append(heading)
        return self.batch_by_heading.get(heading, self.default_batch)

    def generate_triplets_batch(self, *, items: list[dict], **kwargs) -> list[TripletDraftBatch]:
        return [self.generate_triplets(heading=it["heading"], passage_text=it.get("passage_text", "")) for it in items]
