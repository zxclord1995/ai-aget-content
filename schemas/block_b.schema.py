"""
Схема артефакта Блока B ("Skeleton", шаги 6-7 пайплайна 5.1c).

Источник правды — Master Prompt v6.6:
  - Skeleton H2 (Шаг 6, раздел 1.5) и формулы F1-F9 (раздел 9.1).
  - Классификация осей 1.4h -> класс H2 (переносится из Block A).
  - Skeleton Matrix Validation V1-V4 (правило 5.1e).
  - Structural Baseline Layer — 4 обязательных baseline-H2 (правило 5.1d).
  - Decision Support Blocks — 2 обязательных H2 (правило 5.1h).
  - Расширенная структура product-YMYL — 3 обязательных H2 (правило 5.1f).
  - B.5 Bold-anchor map — overlay-патч из v7.3/v8.2 поверх Skeleton, активируется
    NicheConfig.niche.use_bold_anchor_overlay (см. docstring block_a.schema.py).

Гейт B->C ("тест 1.5 на дубли пройден для каждой пары H2") реализуется в
orchestrator/gates.py, не здесь. Этот файл фиксирует только форму данных, по которой
гейт будет считаться, плюс буквальные структурные нормы (кол-во строк в таблице
сценариев, объём baseline-разделов и т.д.), взятые из текста мастер-промпта.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from common import (
    ArtifactMeta,
    AxisClass1_4h,
    BoldAnchorSource,
    BoldAnchorStatus,
    FanOutAxisType,
    ImprWeightPct,
    NonEmptyStr,
    OverlayFlags,
    PassageFormula,
    PipelineBlock,
)

# ---------------------------------------------------------------------------
# Skeleton — основная таблица B.1
# ---------------------------------------------------------------------------


class HeadingLevel(str, Enum):
    H1 = "H1"
    H2 = "H2"
    H3 = "H3"


class SkeletonSectionRole(str, Enum):
    """Функциональная роль секции — откуда она взялась в Skeleton."""

    CONTENT = "content"  # обычный content-H2 из fan-out/GSC осей (1.4h)
    BASELINE = "baseline"  # правило 5.1d: FAQ / Методология / Отв.игра / Источники
    PRODUCT_COMPARISON = "product_comparison"  # правило 5.1f
    PROS_CONS = "pros_cons"  # правило 5.1f
    SUPPORT_CONTACTS = "support_contacts"  # правило 5.1f
    DECISION_WHEN_NOT = "decision_when_not"  # правило 5.1h, H2 #1
    DECISION_SCENARIOS = "decision_scenarios"  # правило 5.1h, H2 #2
    FAILURE_DIAGNOSIS = "failure_diagnosis"  # правило 5.1j (rules/block_b_rules.md)


class SkeletonRow(BaseModel):
    """Одна строка B.1: H2 № x заголовок x GSC-ось x PAA-кластер x формула F1-F9 x impr% x роль."""

    model_config = ConfigDict(extra="forbid")

    number: Annotated[int, Field(ge=1)]
    heading: NonEmptyStr
    level: HeadingLevel = HeadingLevel.H2
    gsc_axis_ref: str | None = Field(None, description="Ссылка на GscAxisRow.axis_name из A.1")
    paa_cluster_ref: str | None = Field(None, description="Ссылка на PaaQuestionRow из A.4")
    formula: PassageFormula | None = None
    impr_pct: ImprWeightPct | None = None
    role: SkeletonSectionRole = SkeletonSectionRole.CONTENT
    axis_class: AxisClass1_4h | None = Field(
        None, description="Класс по матрице 1.4h; baseline/5.1f/5.1h-строки могут быть None"
    )
    fanout_axis_type: FanOutAxisType | None = Field(
        None,
        description=(
            "Категория из 8 fan-out осей (1.6), которую закрывает этот content-H2. "
            "Нужна отдельно от gsc_axis_ref/axis_class: те про impr-вес и покрытие "
            "конкурентами, а это — про то, какую V4-категорию (5.1e: DEFINITIONAL/"
            "PROCEDURAL/CONDITIONAL) считать в structural balance. Без этого поля "
            "skeleton_validator.py не может посчитать V4 иначе как гадая по тексту "
            "заголовка — добавлено при обнаружении этого пробела на Этапе 4."
        ),
    )

    # --- Outline-бриф (делегирование планирования LLM, чтобы разные H2 не
    # дублировали друг друга по смыслу — см. обсуждение сессии про спам в FAQ) ---
    content_brief: str | None = Field(
        None, description="1-3 предложения: о чём именно этот H2, чем отличается от остальных"
    )
    must_use_facts: list[str] = Field(
        default_factory=list,
        description="Подмножество key_facts, назначенное ИМЕННО этому H2 — не дублируется в других строках",
    )
    # 2026-09-30, по прямому запросу оператора: content_brief — одна рыхлая
    # прозаическая строка, пытающаяся быть одновременно и целью, и содержанием,
    # и границами раздела. Разведено на два явных поля, назначает outline_builder
    # (видит всю страницу разом, лучшее место для решения границ между H2, чем
    # passage_writer в Block C, который реконструирует их из чужих content_brief
    # через _sibling_block — реальный прогон 2026-09-30 показал, что раздел всё
    # равно раскрыл детали, зарезервированные за соседним H2, несмотря на
    # предложение-оговорку внутри content_brief).
    key_theses: list[str] = Field(
        default_factory=list,
        description="2-4 коротких тезиса/пункта, которые ОБЯЗАНЫ попасть в текст этого H2 — конкретные "
        "утверждения, не общая тема (напр. 'фрибет активируется первым депозитом', не 'про фрибет')",
    )
    constraints: list[str] = Field(
        default_factory=list,
        description="Темы/аспекты, которые этот H2 НЕ должен раскрывать — закреплены за другими разделами "
        "страницы (напр. 'не суммы фрибета — это в разделе про суммы и условия')",
    )

    # --- overlay v7.3/v8.2: B.5 Bold-anchor map, слитая построчно со Skeleton ---
    bold_anchor_1: str | None = None
    bold_anchor_2: str | None = Field(
        None, description="X.6/4.6: дубль для топ-3 секций по forecast_keys"
    )
    bold_anchor_3: str | None = None
    forecast_keys: Annotated[int, Field(ge=0)] | None = None
    covering_block: str | None = Field(
        None, description="Дозакрывающий блок секции (список/таблица), 4.7 v8.2"
    )
    source_of_idea: BoldAnchorSource | None = None
    status: BoldAnchorStatus | None = None
    check_t7: str | None = None
    mainkey_formula: PassageFormula | None = None


# ---------------------------------------------------------------------------
# Skeleton Matrix Validation V1-V4 (правило 5.1e)
# ---------------------------------------------------------------------------

# Классы, допустимые для H2 (не baseline) по проверке V1.
V1_VALID_H2_CLASSES: frozenset[AxisClass1_4h] = frozenset(
    {
        AxisClass1_4h.MANDATORY_H2,
        AxisClass1_4h.MANDATORY_MID,
        AxisClass1_4h.NICHE_DIFFERENTIATOR,
        AxisClass1_4h.KEEP_CONVERSION,
    }
)


class V1RowResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    heading: NonEmptyStr
    axis_class: AxisClass1_4h
    is_valid: bool


class V2AxisCoverage(BaseModel):
    """Проверка V2: каждая ось A.1 с impr>=2% должна иметь точку входа в текст."""

    model_config = ConfigDict(extra="forbid")

    axis_name: NonEmptyStr
    impr_pct: ImprWeightPct
    covered_by: str | None = Field(
        None, description="heading H2/H3 или FAQ-Q, которые закрывают эту ось; None = пропуск"
    )


class V3KeepConversionCoverage(BaseModel):
    """Проверка V3: все KEEP_CONVERSION оси должны иметь H2 или H3."""

    model_config = ConfigDict(extra="forbid")

    axis_name: NonEmptyStr
    covered_by: str | None = None


class V4StructuralBalance(BaseModel):
    """
    Проверка V4 (без учёта baseline-H2 по 5.1d):
    1 DEFINITIONAL, 1 каталог-инстансов с F7-таблицей, 1 PROCEDURAL,
    0-1 CONDITIONAL, 1-2 KEEP_CONVERSION, 0-2 NICHE_DIFFERENTIATOR.
    """

    model_config = ConfigDict(extra="forbid")

    definitional_count: Annotated[int, Field(ge=0)]
    catalog_with_f7_table_count: Annotated[int, Field(ge=0)]
    procedural_count: Annotated[int, Field(ge=0)]
    conditional_count: Annotated[int, Field(ge=0)]
    keep_conversion_count: Annotated[int, Field(ge=0)]
    niche_differentiator_count: Annotated[int, Field(ge=0)]


class SkeletonMatrixValidation(BaseModel):
    """
    Результат V1-V4. Само решение passed/failed и retry_step — это orchestrator/gates.py
    (правило 5.1e: "если хотя бы одна из 4 проверок не пройдена — переход в C запрещён").
    Здесь фиксируется только собранный результат, на основании которого гейт считается.
    """

    model_config = ConfigDict(extra="forbid")

    v1_results: list[V1RowResult] = Field(default_factory=list)
    v2_axis_coverage: list[V2AxisCoverage] = Field(default_factory=list)
    v3_keep_conversion_coverage: list[V3KeepConversionCoverage] = Field(default_factory=list)
    v4_structural_balance: V4StructuralBalance


class SubintentCoverage(BaseModel):
    """
    Ф3 SIC (SPEC-перестройка legalbet-text, 2.2 плана внедрения legalbet-skill):
    покрытие инвентаря подинтентов (semantic_gap_agent.SubintentRow) уже
    построенным Skeleton'ом/FAQ-outline. None на BlockBArtifact.subintent_
    coverage = semantic_gap_client не был передан этому прогону (не ошибка —
    тот же паттерн "нет источника", что FlexibleSection.available=False в
    Block A) — считать пороги в этом случае бессмысленно, не 0/0.
    """

    model_config = ConfigDict(extra="forbid")

    core_total: Annotated[int, Field(ge=0)] = 0
    core_closed: Annotated[int, Field(ge=0)] = 0
    peripheral_total: Annotated[int, Field(ge=0)] = 0
    peripheral_closed: Annotated[int, Field(ge=0)] = 0
    uncovered_core_phrasings: list[str] = Field(default_factory=list)

    @property
    def sic_core(self) -> float:
        return round(self.core_closed / self.core_total, 4) if self.core_total else 1.0

    @property
    def sic_peripheral(self) -> float:
        return round(self.peripheral_closed / self.peripheral_total, 4) if self.peripheral_total else 1.0

    @property
    def is_ok(self) -> bool:
        # Пороги Ф3 (SPEC §11): ядро 1.00, периферия >=0.60 — оба [ГИП].
        return self.sic_core >= 1.0 and self.sic_peripheral >= 0.6


# ---------------------------------------------------------------------------
# Structural Baseline Layer — 4 обязательных baseline-H2 (правило 5.1d)
# ---------------------------------------------------------------------------


class BaselineSectionType(str, Enum):
    FAQ = "FAQ"
    METHODOLOGY = "Методология проверки"
    RESPONSIBLE_GAMING = "Ответственная игра / Дисклеймер"
    SOURCES = "Источники"


# Норма объёма слов по разделу (5.1d, таблица). Используется тестами/валидацией в Block C,
# здесь фиксируется как справочная норма для Skeleton-планирования.
BASELINE_WORD_COUNT_NORM: dict[BaselineSectionType, tuple[int, int]] = {
    BaselineSectionType.FAQ: (400, 700),
    BaselineSectionType.METHODOLOGY: (200, 400),
    BaselineSectionType.RESPONSIBLE_GAMING: (150, 300),
    BaselineSectionType.SOURCES: (50, 150),
}


class BaselineSectionEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section_type: BaselineSectionType
    heading: NonEmptyStr
    is_present: bool = False
    required: bool = Field(
        True,
        description=(
            "FAQ/Методология/Отв.игра — всегда обязательны для YMYL (5.1d); "
            "Отв.игра обязательна только для гэмблинг/финансового сектора; "
            "Источники — опционально"
        ),
    )


# ---------------------------------------------------------------------------
# Правило 5.1f — 3 доп. content-H2 для product-страниц YMYL с pivot
# ---------------------------------------------------------------------------


class ComparisonTableSpec(BaseModel):
    """H2 «Сравнение [продукта] с другими [категория]» — 5.1f п.1."""

    model_config = ConfigDict(extra="forbid")

    competitors_in_table: Annotated[int, Field(ge=2, le=3)]
    parameters_count: Annotated[int, Field(ge=5, le=7)]
    has_interpretation_sentences: bool = Field(
        True, description="1-2 предложения интерпретации после таблицы"
    )


class ProsConsTableSpec(BaseModel):
    """H2 «Преимущества и недостатки [продукта]» — 5.1f п.2."""

    model_config = ConfigDict(extra="forbid")

    rows_count: Annotated[int, Field(ge=5, le=7)]
    is_factual_not_marketing: bool = True


class SupportContactsSpec(BaseModel):
    """H2 «Служба поддержки и контакты [бренд]» — 5.1f п.3."""

    model_config = ConfigDict(extra="forbid")

    channels: list[NonEmptyStr] = Field(..., min_length=1, description="телефон/чат/email/мессенджер")


# ---------------------------------------------------------------------------
# Правило 5.1h — 2 обязательных Decision Support H2
# ---------------------------------------------------------------------------


_WHEN_NOT_BANNED_GENERIC_PHRASES: tuple[str, ...] = ("не для всех", "не подходит для скептиков")


class WhenNotToTakeSpec(BaseModel):
    """H2 #1 «Когда не стоит брать / не подходит» — маркированный список 3-5 пунктов."""

    model_config = ConfigDict(extra="forbid")

    bullet_points: list[NonEmptyStr] = Field(..., min_length=3, max_length=5)

    # Проверка "без общих слов" (5.1h) — это чек-лист-пункт (Блок E), не структурный
    # инвариант: черновик с общей формулировкой должен оставаться представимым, чтобы
    # гейт/чек-лист мог его найти и вернуть на доработку. Поэтому non-raising property.
    @property
    def has_generic_wording(self) -> bool:
        return any(
            banned in point.lower()
            for point in self.bullet_points
            for banned in _WHEN_NOT_BANNED_GENERIC_PHRASES
        )


class ScenarioTableRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    situation: NonEmptyStr
    recommendation: NonEmptyStr
    reason: NonEmptyStr = Field(
        ..., description="Обязателен числовой/проверяемый аргумент, не 'потому что лучше'"
    )


class ScenarioTableSpec(BaseModel):
    """H2 #2 «Таблица сценариев выбора» — таблица 5-7 строк x 3 колонки."""

    model_config = ConfigDict(extra="forbid")

    rows: list[ScenarioTableRow] = Field(..., min_length=5, max_length=7)


class DecisionSupportBlocks(BaseModel):
    model_config = ConfigDict(extra="forbid")

    when_not_to_take: WhenNotToTakeSpec | None = None
    scenario_table: ScenarioTableSpec | None = None


class FaqOutlineRow(BaseModel):
    """
    Курированный FAQ-план (Block B, не Block C): исходные GSC/PAA-вопросы часто
    near-duplicate ('как ввести промокод бет бум' / 'как ввести промокод при
    регистрации бет бум') — здесь модель, видя ВСЕ вопросы и весь Skeleton разом,
    схлопывает дубли по смыслу и даёт каждому оставшемуся вопросу отдельный бриф,
    чтобы passage_writer не писал 8 раз один и тот же ответ про регистрацию.
    """

    model_config = ConfigDict(extra="forbid")

    question: NonEmptyStr
    content_brief: NonEmptyStr = Field(
        ..., description="Коротко: что должно быть в ответе, чем он отличается от других FAQ и от content-H2"
    )
    must_use_facts: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Итоговый артефакт block_b.json
# ---------------------------------------------------------------------------


class BlockBArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    meta: ArtifactMeta
    active_overlays: OverlayFlags = Field(default_factory=OverlayFlags)

    skeleton: list[SkeletonRow] = Field(..., min_length=1)
    validation: SkeletonMatrixValidation
    faq_outline: list[FaqOutlineRow] = Field(default_factory=list)
    subintent_coverage: SubintentCoverage | None = Field(
        None, description="Ф3 SIC — None, если semantic_gap_client не передан этому прогону"
    )

    baseline_sections: list[BaselineSectionEntry] = Field(default_factory=list)
    product_ymyl_5_1f: dict[str, ComparisonTableSpec | ProsConsTableSpec | SupportContactsSpec] = Field(
        default_factory=dict,
        description="Ключи: 'comparison' / 'pros_cons' / 'support_contacts' — только для product-YMYL с pivot",
    )
    decision_support_5_1h: DecisionSupportBlocks = Field(default_factory=DecisionSupportBlocks)
    table_headings: list[str] = Field(
        default_factory=list,
        description=(
            "2026-09-26, по прямому запросу оператора ('минимум 2, максимум 5 таблиц на "
            "странице, модель распределяет'): content-H2 (heading, точное совпадение), "
            "выбранные outline_builder_agent для формата comparison_table — решение разом по "
            "всему Skeleton с явным бюджетом (agents/block_b/pipeline.py считает остаток после "
            "обязательных 5.1f PRODUCT_COMPARISON/PROS_CONS секций, см. baseline_builder.py), "
            "вместо прежней эвристики по ключевым словам заголовка на Block C без общего лимита "
            "на страницу. Пусто по умолчанию — обратная совместимость со старыми артефактами/тестами."
        ),
    )

    @model_validator(mode="after")
    def _meta_block_is_b(self) -> "BlockBArtifact":
        if self.meta.block != PipelineBlock.B:
            raise ValueError("BlockBArtifact.meta.block должен быть PipelineBlock.B")
        return self

    @property
    def exact_duplicate_headings(self) -> list[str]:
        """
        Буквальные (case-insensitive) дубли заголовков — частный случай "Теста 1.5"
        (гейт B->C, правило 5.1c: "вернуться к Шагу 6" при обнаружении). Это
        non-raising property, а не хард-валидатор, чтобы неудачный Skeleton можно
        было сконструировать, залогировать и откатить.

        Честная оговорка (2026-09-20): полная версия теста 1.5 ("можно ли понять
        H2 без остального текста?", семантические почти-дубли типа "вывод
        выигрыша"/"как вывести фрибет") НЕ живёт нигде в коде — ни здесь, ни в
        orchestrator/gates.py (более ранняя версия этого докстринга ошибочно
        утверждала обратное). Семантическое сравнение не сводится к
        счёту/сравнению/regex (ТЗ 2.5), поэтому вся ответственность на
        skeleton_builder_agent.py — см. промпт (build_skeleton_user_content,
        финальная проверка) и rules/block_b_rules.md.
        """

        seen: dict[str, int] = {}
        dupes: list[str] = []
        for row in self.skeleton:
            key = row.heading.strip().lower()
            if key in seen:
                dupes.append(row.heading)
            else:
                seen[key] = row.number
        return dupes
