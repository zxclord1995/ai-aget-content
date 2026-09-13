"""
schemas/fact_library.schema.py — контракты фактовой библиотеки по нише.

Отдельный слой хранения (не привязан к одной странице-проекту, в отличие от
block_a.json..block_e.json): факты конкурентов извлекаются один раз, верифицируются
консенсусом и накапливаются по ключу (vertical, entity) между проектами.

Канон хранения — JSONL (1 факт = 1 строка `Fact.model_dump_json()`), см.
fact_library/store.py. Ручные правки — corrections.yaml (patch поверх, ключ = Fact.id),
см. fact_library/merge.py. Форма и правила слияния описаны в fact_library/README.md.

Словарь уровней доверия переиспользуется из schemas.common.VerifiedSource — тот же,
что колонка 27 триплет-таблицы Блока D (правило 3.11), чтобы hallucination_audit.py
мог сверяться с библиотекой напрямую, без конвертации уровней.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from common import VerifiedSource

# ---------------------------------------------------------------------------
# Справочные категории для vertical="betting" (не enforced на уровне схемы —
# категория валидируется против library/<vertical>/taxonomy.yaml в normalize.py,
# чтобы контракт оставался vertical-агностичным). Держим здесь как единый
# список-ориентир для промпта экстрактора и тестов.
# ---------------------------------------------------------------------------

BETTING_FACT_CATEGORIES: tuple[str, ...] = (
    "APP_TECH",      # ОС, версия приложения, размер APK, мин. требования устройства
    "INSTALL",       # способ установки: RuStore / APK / App Store / TestFlight, обход ограничений
    "APP_BONUS",     # бонус за установку приложения, фрибет, условия отыгрыша именно в приложении
    "LICENSE",       # ФНС/ЕЦУПИС, номер лицензии, юрлицо, легальность
    "FEATURES",      # функции: live, кэшаут, стрим, экспресс/мультиставка, статистика
    "IDENTITY",      # идентификация: Госуслуги, ЦУПИС, паспорт, офис партнёра
    "LIMITS",        # мин./макс. депозит, ставка, вывод; сроки вывода
    "PAYMENTS",      # платёжные методы, карты, СБП, электронные кошельки
    "SUPPORT",       # каналы поддержки, время ответа, телефон, чат
    "RATING",        # оценка в сторах, число установок/отзывов
    "COMPANY",       # год основания, бренд, владелец, история
    "OTHER",         # не попало ни в одну категорию (кандидат на новую категорию таксономии)
)


class FactStatus(str, Enum):
    """Жизненный цикл факта в библиотеке."""

    ACTIVE = "ACTIVE"          # верифицирован, используется генератором текста
    CONFLICTED = "CONFLICTED"  # источники расходятся в значении — в генератор НЕ отдаётся
    STALE = "STALE"            # давно не встречался в свежих прогонах (last_seen устарел)
    SUPERSEDED = "SUPERSEDED"  # заменён более новым/точным фактом с тем же id (см. corrections)
    DELETED = "DELETED"        # помечен ошибочным вручную (corrections.yaml)


class SourceDoc(BaseModel):
    """Один документ-источник, в котором факт встречен, с дословной цитатой."""

    model_config = ConfigDict(extra="forbid")

    doc_hash: str = Field(..., description="sha1 очищенного текста документа (fact_library/ingest.py)")
    domain: str | None = Field(None, description="Домен источника, если известен из .mhtml/URL")
    url: str | None = None
    source_file: str = Field(..., description="Имя исходного файла конкурента")
    quote: str = Field(..., description="Дословный фрагмент, из которого извлечён факт")
    extracted_at: date = Field(default_factory=lambda: datetime.now(timezone.utc).date())
    is_official: bool = Field(
        False, description="True, если domain совпал с официальным доменом бренда (OSL-слой)"
    )


class ConflictValue(BaseModel):
    """Альтернативное значение факта, не совпавшее с основным (value/unit)."""

    model_config = ConfigDict(extra="forbid")

    value: str
    unit: str | None = None
    value_text: str | None = None
    consensus_count: Annotated[int, Field(ge=0)] = 0
    source_docs: list[SourceDoc] = Field(default_factory=list)


class Fact(BaseModel):
    """
    Один атомарный проверяемый факт о сущности ниши.

    id — стабильный ключ `{entity_slug|_generic}/{category}/{predicate}`, по нему идёт
    дедуп и merge между документами и прогонами (fact_library/merge.py). Пара
    (value, unit) — нормализованное значение (fact_library/normalize.py); для
    нечисловых фактов заполняется value_text, а value = value_text.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., description="{entity_slug|_generic}/{category}/{predicate}")
    vertical: str = Field(..., description="Ниша, напр. 'betting'")
    entity: str | None = Field(None, description="Бренд/продукт; None для фактов уровня ниши (_generic)")
    category: str = Field(..., description="Категория из library/<vertical>/taxonomy.yaml")
    predicate: str = Field(..., description="snake_case ключ факта, напр. 'android_apk_size'")
    predicate_label: str = Field(..., description="Человекочитаемое имя предиката (RU)")

    value: str = Field(..., description="Нормализованное значение (число как строка либо текст)")
    unit: str | None = Field(None, description="Единица измерения после нормализации, напр. 'МБ'")
    value_text: str | None = Field(None, description="Полное значение для нечисловых фактов")
    statement_ru: str = Field(..., description="Готовая формулировка факта одним предложением")

    verification: VerifiedSource = Field(
        VerifiedSource.UNVERIFIED,
        description="OSL / SERP-3+ / SERP-1-2 / OWN / UNVERIFIED (schemas.common.VerifiedSource)",
    )
    consensus_count: Annotated[int, Field(ge=0)] = Field(
        0, description="Число независимых доменов-источников, подтвердивших основное значение"
    )
    status: FactStatus = FactStatus.ACTIVE
    locked: bool = Field(
        False,
        description="True — merge не трогает value/verification/status, только дописывает source_docs",
    )

    source_docs: list[SourceDoc] = Field(default_factory=list)
    conflicts: list[ConflictValue] = Field(
        default_factory=list, description="Альтернативные значения из других источников"
    )

    first_seen: date = Field(default_factory=lambda: datetime.now(timezone.utc).date())
    last_seen: date = Field(default_factory=lambda: datetime.now(timezone.utc).date())
    note: str | None = Field(None, description="Комментарий, обычно из corrections.yaml")


class DroppedFact(BaseModel):
    """
    Факт, извлечённый экстрактором, но НЕ прошедший порог доверия (по умолчанию —
    консенсус < 3 доменов и не официальный источник). Пишется в dropped.jsonl для
    контроля — чтобы редкие/новые факты не исчезали молча.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    category: str
    predicate: str
    predicate_label: str
    value: str
    unit: str | None = None
    value_text: str | None = None
    statement_ru: str
    consensus_count: Annotated[int, Field(ge=0)] = 0
    reason: str = Field(..., description="Почему отброшен, напр. 'consensus 1 < 3, не official'")
    source_docs: list[SourceDoc] = Field(default_factory=list)
    dropped_at: date = Field(default_factory=lambda: datetime.now(timezone.utc).date())


# ---------------------------------------------------------------------------
# Промежуточные модели конвейера (ingest -> extract -> normalize -> verify -> merge)
# ---------------------------------------------------------------------------


class CleanDoc(BaseModel):
    """Очищенный документ конкурента после fact_library/ingest.py."""

    model_config = ConfigDict(extra="forbid")

    doc_hash: str
    source_file: str
    domain: str | None = None
    url: str | None = None
    title: str | None = None
    text: str = Field(..., description="Видимый текст статьи без nav/footer, схлопнутые повторы")


class RawFact(BaseModel):
    """
    Один факт, как его вернул LLM-экстрактор (fact_library/extractor_agent.py),
    ДО нормализации единиц и маппинга предиката на таксономию.
    """

    model_config = ConfigDict(extra="forbid")

    category: str = Field(..., description="Категория из переданной экстрактору таксономии, либо 'OTHER'")
    predicate_key: str = Field(..., description="snake_case; из таксономии либо новый кандидат")
    predicate_label: str = Field(..., description="Человекочитаемое имя предиката (RU)")
    is_new_predicate: bool = Field(
        False, description="True — predicate_key не из переданной таксономии, кандидат в taxonomy_unmapped.yaml"
    )
    value: str = Field(..., description="Значение как в тексте (число/дата/короткая фраза)")
    unit: str | None = Field(None, description="Единица как в тексте, если применимо ('МБ', 'дней')")
    value_text: str | None = Field(None, description="Полная фраза-значение для нечисловых фактов")
    statement_ru: str = Field(..., description="Факт одним самодостаточным предложением")
    quote: str = Field(..., description="Дословный фрагмент исходного текста (<= 300 симв.)")
    about_entity: bool = Field(
        ..., description="True — факт именно о целевом бренде, а не о другом упомянутом букмекере"
    )


class RawFactBatch(BaseModel):
    """Ответ экстрактора по одному документу."""

    model_config = ConfigDict(extra="forbid")

    facts: list[RawFact] = Field(default_factory=list)


class ExtractedFact(BaseModel):
    """RawFact после normalize.py: единицы канонизированы, predicate -> итоговый slug."""

    model_config = ConfigDict(extra="forbid")

    category: str
    predicate: str
    predicate_label: str
    is_new_predicate: bool = False
    value: str
    unit: str | None = None
    value_text: str | None = None
    statement_ru: str
    source_doc: SourceDoc


class BuildReport(BaseModel):
    """Итог одного прогона fact_library/build.py."""

    model_config = ConfigDict(extra="forbid")

    vertical: str
    entity: str | None
    docs_ingested: int = 0
    raw_facts: int = 0
    facts_after_normalize: int = 0
    merged_active: int = 0
    merged_conflicted: int = 0
    dropped: int = 0
    new_predicates: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
