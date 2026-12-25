"""
Схема артефакта Блока A ("Входные таблицы", шаги 1-5b пайплайна 5.1c).

Источник правды — Master Prompt v6.6, Часть 1 (1.1-1.4i), Часть 9.7c/9.9/9.10, правило 1.5.
Также содержит NicheConfig — по указанию niche_config_template.md ("Claude Code должен
заложить в схему block_a.schema.py с первого прохода").

ВАЖНО про версии: TZ_SEO_Pipeline_Architecture.md требует следовать структуре v6.6
(раздел 5.1c) как источнику правды. Мастер-промпты v7.3/v8.2 — это патчи с более узким
скоупом (Bold-anchor methodology), не отдельная архитектура. Пользователь подтвердил:
"7 и 8 — это патчи промта 66... некоторые моменты нужно учесть". Патчи, которые реально
дополняют v6.6 (а не дублируют то, что в v6.6 уже есть как A.9/A.10/9.9/9.10), заведены
как опциональные overlay-поля, активируемые флагом NicheConfig.niche.use_bold_anchor_overlay:
  - PfsRow.source_consensus_count / usage_locations — из v8.2 раздела 5.1.
  - BoldFamilyRow.forecast_keys/source_of_idea/status/check_t7/uniqueness_pct/mainkey_formula
    — операционные поля v7.3 X.3-X.4 / v8.2 4.1-4.6, наложенные на уже существующий
    в v6.6 артефакт A.10 (bold-семьи, правило 9.10), а не новая сущность.

НЕ включено на этом этапе: агенты, калибровка порогов, gate-логика (это Этап 2/3 ТЗ).
Числовые ограничения ниже — это буквальные нормы из мастер-промпта (границы формата),
а не калиброванные пороги принятия решений.

A.12 Attribute Map (правило 3.12, 11 классов атрибутов) добавлен на Этапе 7 — на Этапе 1
это правило было явно помечено отсутствующим в изученной части документа; найдено при
работе над Блоком D и добавлено сюда по решению пользователя, см. class AttributeClass.

ФОРМАТ ВХОДНЫХ ДАННЫХ A.1-A.11 — ГИБКИЙ, ПО РЕШЕНИЮ ПОСЛЕ РАЗБОРА РЕАЛЬНЫХ ФАЙЛОВ:
На проекте реально встретились две структурно разные "сырые" формы для одного и того
же концептуально источника: bbbold.xlsx (кастомный SERP-парсер: query/pos/url/domain/
text_bolds/...) и GSC UI export "Performance on Search" (Queries/Pages/Countries/...).
Не на всех проектах вообще есть GSC (нет доступа) или инструмент для подсветок именно
в таком виде — возможен Wordstat, ручной сбор или вообще отсутствие источника.
Решение: секции A.1-A.11 хранятся как common.FlexibleSection (available/source/data:Any),
а не как строго типизированные модели на уровне артефакта. Строгие модели ниже
(GscAxisRow, TnClusterRow, VertexRow и т.д.) оставлены как СПРАВОЧНАЯ форма — то, что
классификатор/коллектор ДОЛЖЕН постараться получить в итоге для проекта с полным
набором источников, и на неё можно опционально провалидировать `data` через
`SomeRowModel.model_validate(row)`, но это не enforced на уровне BlockAArtifact.
Компромисс осознанный: часть числовых гейт-проверок (ТЗ 2.5) в orchestrator/gates.py
придётся писать защитно (dict.get с фолбэками), а не полагаясь на гарантированные поля.
NicheConfig/EntityFrame/PivotDecision остаются строгими — это данные, которые вносит
человек/аналитик, а не сырой экспорт инструмента, их форма не зависит от вендора.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from common import (
    ArtifactMeta,
    AxisClass1_4h,
    BoldAnchorSource,
    BoldAnchorStatus,
    FanOutAxisType,
    FlexibleSection,
    ImprWeightPct,
    NonEmptyStr,
    PageType,
    PassageFormula,
    PipelineBlock,
)

# ---------------------------------------------------------------------------
# NicheConfig — вход пайплайна, по одному на страницу/нишу (niche_config_template.md)
# ---------------------------------------------------------------------------


class EntityFrameConfig(BaseModel):
    """Шаг 1 раздела 5.1 — Entity Frame, зафиксировано ДО fan-out."""

    model_config = ConfigDict(extra="forbid")

    main_entity: NonEmptyStr = Field(..., description='напр. "промокод Fonbet"')
    entity_type: NonEmptyStr = Field(
        ..., description="продукт / услуга / бренд / категория"
    )
    trigger: NonEmptyStr = Field(..., description="что запускает интент пользователя")
    context: NonEmptyStr = Field(..., description="1-2 предложения контекста ниши")


class ProductPivot(str, Enum):
    """Pivot-тип для правила 5.1f (доп. 3 H2) и 5.1h (Decision Support)."""

    PROMOKOD = "промокод"
    BONUS = "бонус"
    FREEBET = "фрибет"
    TARIFF = "тариф"
    POLIS = "полис"
    NONE = "none"


class LocationSensitivity(str, Enum):
    """Правило 8.3.4: трихотомия commodity/non-commodity, определяет обязательные блоки текста."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class GeoFrame(BaseModel):
    """
    Правило 8.1 — пять параметров главной локации страницы, фиксируются ДО
    написания текста (по аналогии с Entity Frame, 1.1). Активен только при
    NicheMeta.is_geo_page=True.

    geo_hierarchy/neighbor_locations/local_landmarks/postal_code/phone_city_code —
    НЕ отдельные "параметры Geo Frame" по буквальному тексту правила 8.1 (там их
    ровно пять: geo_scope/location_sensitivity/local_intent_distance_km/
    is_ambiguous_toponym/locally_significant_queries), а конфигурация, БЕЗ которой
    код-проверки 8.3.2/8.3.3/8.3.5/8.3.6/8.3.12 (agents/block_e/geo_checklist.py)
    физически не могут ничего проверить — вводятся тем же человеком/исследованием
    ниши, что заполняет NicheConfig целиком, не автоматически детектируются (нет
    live-доступа к картам/IP-геолокации в этом пайплайне).
    """

    model_config = ConfigDict(extra="forbid")

    geo_scope: NonEmptyStr = Field(..., description='Главная локация, напр. "Хамовники, Москва"')
    location_sensitivity: LocationSensitivity
    local_intent_distance_km: Annotated[float, Field(ge=0)] | None = None
    is_ambiguous_toponym: bool = Field(False, description="8.3.9: омонимичный топоним, нужен disambiguation-блок")
    locally_significant_queries: list[NonEmptyStr] = Field(default_factory=list, description="8.3.8, LSQ из GSC по локациям")

    geo_hierarchy: list[NonEmptyStr] = Field(
        default_factory=list, description='8.3.2, от узкого к широкому: ["Хамовники","Москва","Россия"]'
    )
    neighbor_locations: list[NonEmptyStr] = Field(default_factory=list, description="8.3.5: соседние районы/города")
    local_landmarks: list[NonEmptyStr] = Field(
        default_factory=list, description="8.3.6: ориентиры/админ.структуры/регуляторы/транспорт, разных типов"
    )
    postal_code: str | None = Field(None, description="8.3.3")
    phone_city_code: str | None = Field(None, description='8.3.12, напр. "+7 495"')


class NicheMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vertical: NonEmptyStr = Field(
        ..., description="беттинг / МФО / страхование / медицина / e-com / ..."
    )
    is_ymyl: bool
    is_geo_page: bool = Field(
        False, description="Активирует geo-overlay (Часть 8) в блоках A/C/E — ТЗ 2.2"
    )
    geo_frame: GeoFrame | None = Field(
        None, description="8.1, обязателен когда is_geo_page=True (не проверяется на уровне схемы, см. gate_a_to_b)"
    )
    optimize_for_aio: bool = Field(
        False, description="Активирует AIO/FSPE-overlay (Часть 9) в блоках C/E — ТЗ 2.2"
    )
    use_bold_anchor_overlay: bool = Field(
        False,
        description=(
            "Активирует операционные поля из патчей v7.3/v8.2 (forecast_keys, "
            "source_of_idea, status, check_t7, MAIN-KEYS anchor) поверх штатного "
            "A.10 из v6.6. Не отдельный блок графа состояний — overlay внутри Block A/B/C."
        ),
    )
    page_type: PageType = PageType.NICHE
    product_pivot: ProductPivot = Field(
        ProductPivot.NONE,
        description="Если задан и is_ymyl — активирует обязательные H2 из правил 5.1f/5.1h",
    )
    excluded_topics: list[str] = Field(
        default_factory=list,
        description=(
            "AS8 Topic Drift Penalty (SPEC-перестройка legalbet-text): термины смежных "
            "ниш, которых не должно быть в содержательных блоках (для беттинга — "
            "казино, слоты, покер, лотереи, форекс, МФО — principles-bukmekery 2.4). "
            "Заполняется один раз под нишу, не требует LLM на каждый прогон — "
            "agents/block_e/topic_drift.py."
        ),
    )
    long_dash_max: Annotated[int, Field(ge=0)] = Field(
        10,
        description=(
            "SPEC-перестройка legalbet-text (4.8): порог числа длинных тире (—) на "
            "странице — маркер AI-почерка сверх нормы. Специфика конкретного сайта/ниши "
            "(SPEC называет для legalbet ≤5), не глобальная константа пайплайна — 10 "
            "здесь просто сохраняет прежнее поведение проектов без явной настройки "
            "(agents/block_e/aggregator.py, SPEC-4.8-long-dash-norm)."
        ),
    )
    yo_letter_max: Annotated[int, Field(ge=0)] = Field(
        0,
        description=(
            "SPEC-перестройка legalbet-text (4.8): порог числа буквы «ё» на странице "
            "(норма — только в названиях брендов, проверяется вручную). Per-project, "
            "как long_dash_max (agents/block_e/aggregator.py, SPEC-4.8-yo-letter)."
        ),
    )


class SearchEngine(str, Enum):
    GOOGLE = "google"
    YANDEX = "yandex"


class TargetConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_query: NonEmptyStr
    url_slug: Annotated[str, Field(pattern=r"^/.*/$")] = Field(
        ..., description="напр. /bk/fonbet/promokod/"
    )
    language: str = "ru"
    search_engines: list[SearchEngine] = Field(default_factory=lambda: [SearchEngine.GOOGLE, SearchEngine.YANDEX])


class InputsAvailable(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gsc_export: bool
    serp_highlights: bool
    competitors_list: bool
    wordstat_export: bool


class NicheConfig(BaseModel):
    """Полный конфиг страницы/ниши — вход для всего пайплайна A..E."""

    model_config = ConfigDict(extra="forbid")

    entity_frame: EntityFrameConfig
    niche: NicheMeta
    target: TargetConfig
    inputs_available: InputsAvailable


# ---------------------------------------------------------------------------
# A.1 — GSC-оси с impr-весом (1.4c, второй проход 1.4d, классификация 1.4h)
# ---------------------------------------------------------------------------


class GscAxisRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    axis_name: NonEmptyStr
    axis_keywords: list[NonEmptyStr] = Field(..., min_length=1)
    impr_sum: Annotated[int, Field(ge=0)]
    impr_pct: ImprWeightPct
    class_1_4h: AxisClass1_4h | None = Field(
        None, description="Заполняется после применения матрицы 1.4h (нужен A.6 CSM)"
    )
    competitor_coverage_n: Annotated[int, Field(ge=0, le=10)] | None = Field(
        None, description="Числитель покрытия конкурентами (см. CsmCompetitorRow), N из N/total"
    )
    second_pass_reclassified: bool = Field(
        False, description="Ось обнаружена/переоценена вторым проходом 1.4d"
    )
    morph_groups: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Морфо-группы хвостов этой оси — гейт A->B требует >=1 при impr_pct>=3",
    )


class BlockA1GscAxes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    core_vertex_query: NonEmptyStr = Field(..., description='напр. "фонбет за регистрацию"')
    gsc_period_days: Annotated[int, Field(ge=28, le=90)] = 28
    total_impr: Annotated[int, Field(ge=0)]
    axes: list[GscAxisRow] = Field(..., min_length=1)


# ---------------------------------------------------------------------------
# A.2 — каталог подсветок T1-Tn (1.4b) + 3 слоя SERP (1.4b-EXT)
# ---------------------------------------------------------------------------


class FrequencyTier(str, Enum):
    HUNDREDS = "сотни"
    MEDIUM = "средне"
    FEW = "мало"
    DO_NOT_MENTION = "НЕ упоминать"  # T20-подобные: конкурентные коды


class TnClusterRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cluster_id: Annotated[str, Field(pattern=r"^T\d+[a-z]?(-\d+[a-z]?)?$")] = Field(
        ..., description="T1, T2b, T21-24 и т.д."
    )
    cluster_name: NonEmptyStr
    frequency_tier: FrequencyTier
    main_words: list[NonEmptyStr] = Field(..., min_length=1)


class BlockA2Catalog(BaseModel):
    """
    Правило 1.4b: 20-26 кластеров, построенных из топ-30 SERP-сниппетов Google.
    Правило 1.4b-EXT добавляет Слой 2 (Full Snippet) и Слой 3 (OSL) — последний
    материализуется отдельно как A.5 PFS, здесь фиксируется только сам факт разбора слоёв.
    """

    model_config = ConfigDict(extra="forbid")

    source_query: NonEmptyStr
    serp_snippets_analyzed: Annotated[int, Field(ge=1)] = 30
    clusters: list[TnClusterRow] = Field(..., min_length=1)
    official_source_domain: str | None = Field(
        None, description="Домен бренда для Слоя 3 OSL (1.4b-EXT), напр. fon.bet"
    )


# ---------------------------------------------------------------------------
# A.3 — Цитатные группы: биграммы/триграммы из GSC-хвостов (2.2c)
# ---------------------------------------------------------------------------


class CitationGroupRow(BaseModel):
    """
    Топ-15 биграмм / топ-15 триграмм по impr-весу (2.2c). Обязательны, если impr>400.
    Минимумы буквальных вхождений (4.1f) считаются в Блоке E — здесь только требование.
    """

    model_config = ConfigDict(extra="forbid")

    phrase: NonEmptyStr
    n_words: Annotated[int, Field(ge=2, le=3)]
    impr_sum: Annotated[int, Field(ge=0)]

    @property
    def is_mandatory(self) -> bool:
        return self.impr_sum > 400


class BlockA3CitationGroups(BaseModel):
    model_config = ConfigDict(extra="forbid")

    top_bigrams: list[CitationGroupRow] = Field(..., max_length=15)
    top_trigrams: list[CitationGroupRow] = Field(..., max_length=15)

    @field_validator("top_bigrams")
    @classmethod
    def _check_bigrams(cls, v: list[CitationGroupRow]) -> list[CitationGroupRow]:
        for row in v:
            if row.n_words != 2:
                raise ValueError(f"top_bigrams содержит фразу с n_words={row.n_words}: {row.phrase!r}")
        return v

    @field_validator("top_trigrams")
    @classmethod
    def _check_trigrams(cls, v: list[CitationGroupRow]) -> list[CitationGroupRow]:
        for row in v:
            if row.n_words != 3:
                raise ValueError(f"top_trigrams содержит фразу с n_words={row.n_words}: {row.phrase!r}")
        return v


# ---------------------------------------------------------------------------
# A.4 — PAA-карта
# ---------------------------------------------------------------------------


class PaaQuestionRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: NonEmptyStr
    trigger_count: Annotated[int, Field(ge=0)]
    fanout_axis: FanOutAxisType | None = None
    is_gap: bool = Field(
        False, description="GAP-тип 4 (правило 1.5): вопрос без полного ответа в топ-10"
    )
    target_h2_or_faq: str | None = None


class BlockA4PaaMap(BaseModel):
    model_config = ConfigDict(extra="forbid")

    questions: list[PaaQuestionRow] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# A.5 — Product Fact Sheet, PFS (1.4b-EXT, Слой 3 OSL)
# ---------------------------------------------------------------------------


class PfsRowScope(str, Enum):
    """
    2026-09-28, реальный прогон legalbet_promokod_baltbet: fact_library всегда
    домешивает library/<vertical>/_generic/facts.jsonl (общие факты ниши, не про
    конкретный бренд) в a5_pfs наравне с entity-специфичными строками — ничто в
    самой строке PfsRow не отличало "подтверждено для ЭТОГО бренда" от "общая
    норма индустрии, взятая с чужой общей страницы". Итог на живом прогоне:
    triplet_generator честно перенёс общий факт ("окно для первого депозита
    7-30 дней" — с общей страницы sport.vbr.ru/bonuses/, ни разу не о Балтбет) в
    текст про Балтбет конкретно, Hallucination Audit (3.11) его не подтвердил
    (UNVERIFIED) — не потому что факт неверный вообще, а потому что он не про
    ЭТОТ бренд. ENTITY — то же самое, что уже было раньше (OSL/SERP-consensus в
    pfs_builder.py, entity-специфичные строки fact_library) — построено ИЗ данных
    об этом конкретном бренде/продукте, даже если сам метод сбора шумный.
    NICHE_GENERIC — единственный источник сегодня: fact_library _generic слой.
    """

    ENTITY = "entity"
    NICHE_GENERIC = "niche_generic"


class PfsRow(BaseModel):
    """
    15-25 строк ground-truth фактов из Official Source Layer.
    source_consensus_count/usage_locations — патч из v8.2 (раздел 5.1/5.2):
    "каждый PFS-якорь проверяется на >=3 источниках". Не обязателен в v6.6-режиме.
    """

    model_config = ConfigDict(extra="forbid")

    parameter: NonEmptyStr
    value: NonEmptyStr
    source_url: NonEmptyStr
    confidence: Annotated[float, Field(ge=0, le=1)] = 1.0
    duplicates_in_serp: Annotated[int, Field(ge=0)] = 0
    source_consensus_count: Annotated[int, Field(ge=0)] | None = Field(
        None, description="v8.2-патч: число независимых источников, подтвердивших факт"
    )
    usage_locations: list[NonEmptyStr] | None = Field(
        None, description='v8.2-патч: "где использовать", напр. ["LEAD", "H2 На фрибет", "FAQ"]'
    )
    scope: PfsRowScope = Field(
        PfsRowScope.ENTITY,
        description="entity (по умолчанию) — факт построен из данных именно об этом бренде/"
        "продукте (OSL/SERP-consensus в pfs_builder.py, entity-факты fact_library). "
        "niche_generic — общая норма ниши (fact_library _generic), не проверена для "
        "конкретной сущности страницы — см. докстринг PfsRowScope.",
    )


class BlockA5Pfs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rows: list[PfsRow] = Field(
        default_factory=list,
        description="Норма мастер-промпта — 15-25 строк; не блокируется здесь на этапе схемы",
    )


# ---------------------------------------------------------------------------
# A.6 — Competitor Structure Map, CSM (1.4f, 1.4g)
# ---------------------------------------------------------------------------


class HeadingClass(str, Enum):
    SEMANTIC = "SEMANTIC"
    STRUCTURAL = "STRUCTURAL"


class CompetitorHeadingRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    heading_text: NonEmptyStr
    level: Annotated[int, Field(ge=1, le=4)]
    heading_class: HeadingClass
    mapped_axis: str | None = Field(
        None, description="Название оси из A.1, на которую смаппен SEMANTIC-заголовок"
    )


class StructuralCompleteness(str, Enum):
    FULL = "full"
    PARTIAL_SNIPPET = "partial-snippet"


class CsmCompetitorRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    competitor_name: NonEmptyStr
    main_url: NonEmptyStr
    h1: str | None = None
    semantic_count: Annotated[int, Field(ge=0)]
    structural_count: Annotated[int, Field(ge=0)]
    headings: list[CompetitorHeadingRow] = Field(default_factory=list)
    structural_completeness: StructuralCompleteness = StructuralCompleteness.FULL
    body_text: str = Field(
        "", description="Полный видимый текст страницы (Этап 6) — для Verified_Source "
        "SERP-3+/SERP-1-2 в Block D (hallucination_audit.py), не только заголовки"
    )


class BlockA6Csm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    competitors: list[CsmCompetitorRow] = Field(..., min_length=1, max_length=5)
    analyzed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def competitor_count(self) -> int:
        return len(self.competitors)


# ---------------------------------------------------------------------------
# A.7 — вершины-биграммы (1.4i) + 5 столбцов хвост-аналитики (9.7c, встроено в A.7)
# ---------------------------------------------------------------------------


class VertexRow(BaseModel):
    """12 столбцов (7 базовых 1.4i + 5 от 9.7c) — правило явно говорит: A.8 отдельно не создаётся."""

    model_config = ConfigDict(extra="forbid")

    vertex: NonEmptyStr
    impr_sum: Annotated[int, Field(ge=0)]
    n_queries: Annotated[int, Field(ge=0)]
    primary_h2: NonEmptyStr
    alt_h2: list[NonEmptyStr] = Field(default_factory=list, max_length=3)
    top_qualifiers: list[NonEmptyStr] = Field(default_factory=list, max_length=5)
    top_3_queries: list[NonEmptyStr] = Field(default_factory=list, max_length=3)
    # 5 столбцов 9.7c:
    tail_tier_assignments: list[NonEmptyStr] | None = None
    best_long_phrase: str | None = None
    alt_long_phrases: list[NonEmptyStr] | None = Field(None, max_length=2)
    solo_entities: list[NonEmptyStr] | None = None
    tier1_required: list[NonEmptyStr] | None = None


class BlockA7Vertices(BaseModel):
    """
    Правило 1.4i: после прогона должно остаться 30-50 рабочих вершин с покрытием
    >=95% impr ядра. Норма зафиксирована в докстринге, не как hard-constraint схемы —
    решение "проходит/не проходит" принимает orchestrator/gates.py (5.1g), не Pydantic.
    """

    model_config = ConfigDict(extra="forbid")

    vertices: list[VertexRow] = Field(..., min_length=1)


# ---------------------------------------------------------------------------
# A.9 — расширение A.7 предикатными данными (9.9), 6 доп. столбцов -> итого 18
# ---------------------------------------------------------------------------


class PredicateGroup(str, Enum):
    """13 канонических predicate-групп ниши (эмпирика 9.9)."""

    INPUT_PROCESS = "INPUT_PROCESS"
    WORK_FUNCTION = "WORK_FUNCTION"
    IS_DEFINITION = "IS_DEFINITION"
    OBTAIN = "OBTAIN"
    AUDIENCE_TARGET = "AUDIENCE_TARGET"
    GIVE_VALUE = "GIVE_VALUE"
    POSSIBILITY = "POSSIBILITY"
    TIME_VALIDITY = "TIME_VALIDITY"
    PUBLISH_SOURCE = "PUBLISH_SOURCE"
    EXISTENCE = "EXISTENCE"
    REQUIRE_CONDITION = "REQUIRE_CONDITION"
    ALTERNATIVE_RESULT = "ALTERNATIVE_RESULT"
    EXPIRE = "EXPIRE"


class PredicateCount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    predicate: NonEmptyStr
    count: Annotated[int, Field(ge=0)]


class PredicateGroupWeight(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group: PredicateGroup
    weight: Annotated[int, Field(ge=0)]


class VertexPredicateData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vertex: NonEmptyStr = Field(..., description="Ссылка на VertexRow.vertex из A.7")
    competitor_tf: Annotated[int, Field(ge=0)] = Field(
        ..., description="Triplet Frequency — число доменов топ-10 с триплетом по вершине"
    )
    top_predicates: list[PredicateCount] = Field(default_factory=list, max_length=5)
    top_predicate_groups: list[PredicateGroupWeight] = Field(default_factory=list, max_length=3)
    top_objects: list[NonEmptyStr] = Field(default_factory=list, max_length=3)
    gap_predicate_groups: list[PredicateGroup] = Field(default_factory=list)
    overlap_penalty_predicates: list[NonEmptyStr] = Field(default_factory=list)


class BlockA9PredicateMap(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entries: list[VertexPredicateData] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# A.10 — bold-семьи, BM25-NF (правило 9.10). Формальный предшественник Bold-anchor
# из v7.3/v8.2 — overlay-поля добавлены сюда, а не как отдельная сущность.
# ---------------------------------------------------------------------------


class BoldFamilyRow(BaseModel):
    """10 столбцов A.10 (9.10) + опциональные overlay-поля патчей v7.3/v8.2."""

    model_config = ConfigDict(extra="forbid")

    parent_phrase: NonEmptyStr
    family_size: Annotated[int, Field(ge=3)] = Field(
        ..., description="Правило 9.10 п.6: фильтр качества требует минимум 3 члена семьи"
    )
    max_domains: Annotated[int, Field(ge=0)]
    total_uses_g: Annotated[int, Field(ge=0)]
    total_uses_y: Annotated[int, Field(ge=0)]
    fs: Annotated[float, Field(ge=0)] = Field(..., description="Family Score, без коррекции")
    fs_adjusted: Annotated[float, Field(ge=0)] = Field(
        ..., description="FS * 0.5**overlap_rank"
    )
    overlap_rank: Annotated[int, Field(ge=0)] = 0
    primary_h2: NonEmptyStr
    contains_vertices: list[NonEmptyStr] = Field(default_factory=list)

    # --- overlay v7.3/v8.2 (активны при niche.use_bold_anchor_overlay=True) ---
    forecast_keys: Annotated[int, Field(ge=0)] | None = Field(
        None, description="X.4/4.3: N_queries_in_cluster * coverage_factor * competitor_strength"
    )
    source_of_idea: BoldAnchorSource | None = None
    status: BoldAnchorStatus | None = None
    check_t7: str | None = Field(
        None, description="Заполняется после публикации через 5-7 дней фактом появления подсветки"
    )
    uniqueness_pct: Annotated[float, Field(ge=0, le=100)] | None = Field(
        None, description="Anti-copy: доля слов, отличающихся от подсветки конкурента (норма >=30%)"
    )
    is_dual_anchor: bool = Field(
        False, description="X.6/4.6: второй anchor разной длины/формы для топ-3 секций"
    )
    mainkey_formula: PassageFormula | None = Field(
        None, description="MAIN-KEYS (2.5/4.6a): формула, которую Google выбрал для топ-1 SERP"
    )

    @model_validator(mode="after")
    def _fs_adjusted_not_greater_than_fs(self) -> "BoldFamilyRow":
        if self.fs_adjusted > self.fs + 1e-9:
            raise ValueError("fs_adjusted не может превышать fs (штраф только понижает)")
        return self


class BlockA10BoldFamilies(BaseModel):
    model_config = ConfigDict(extra="forbid")

    families: list[BoldFamilyRow] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# A.11 — GAP Map (правило 1.5, 5 типов провалов)
# ---------------------------------------------------------------------------


class GapProposalStatus(str, Enum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"


class GapH2Proposal(BaseModel):
    """Свободное предложение LLM: H2, не раскрытый ни у одной страницы топ-10."""

    model_config = ConfigDict(extra="forbid")

    heading: NonEmptyStr
    rationale: NonEmptyStr = Field(..., description="Почему это релевантно вершине и не тривиально")
    evidence: NonEmptyStr = Field(
        ..., description="Сколько страниц топа проверено, что тема не раскрыта"
    )
    status: GapProposalStatus = GapProposalStatus.PENDING


class GapFactProposal(BaseModel):
    """Свободное предложение LLM: конкретный факт/цифра, которого нет ни у одного конкурента."""

    model_config = ConfigDict(extra="forbid")

    fact: NonEmptyStr
    rationale: NonEmptyStr
    evidence: NonEmptyStr
    status: GapProposalStatus = GapProposalStatus.PENDING


class BlockA11GapMap(BaseModel):
    """
    Правило 1.5: не фиксированная таксономия из 5 типов, а открытый анализ —
    модель читает конкурентов и предлагает ровно 2 H2 + 1 факт, которых нет ни
    у кого в топе. Каждое предложение валидируется человеком (status) — гейт
    E->publish (E.6) не пропускает, пока status остаётся PENDING.
    """

    model_config = ConfigDict(extra="forbid")

    h2_proposals: list[GapH2Proposal] = Field(default_factory=list)
    fact_proposal: GapFactProposal | None = None


# ---------------------------------------------------------------------------
# Fan-out / pivot decision (Шаги 2-3 раздела 5.1)
# ---------------------------------------------------------------------------


class FanOutAxisEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    axis_type: FanOutAxisType
    reformulation: NonEmptyStr = Field(..., description="Переформулировка главного запроса")


class PivotDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    needs_own_page: bool
    fanout_axes: list[FanOutAxisEntry] = Field(..., min_length=1)
    unique_entities_pct_vs_cluster: Annotated[float, Field(ge=0, le=100)] | None = Field(
        None, description="70/30-проверка (Шаг 7): доля уникальных entities vs соседние страницы"
    )


# ---------------------------------------------------------------------------
# A.12 — Attribute Map, 11 классов атрибутов главной сущности (правило 3.12)
# ---------------------------------------------------------------------------
#
# Найдено на Этапе 6 в ранее непрочитанной части документа (в Stage 1 правило 3.12
# было явно помечено как отсутствующее в изученном материале) — добавлено на Этапе 7
# по решению пользователя. value здесь — ПЛАНИРУЕМОЕ/источниковое значение атрибута
# (аналог PFS, A.5) — собирается в Block A из PFS/CSM/niche-исследования. Проверка
# "раскрыт ли атрибут в финальном тексте" (location/status COVERED/MISSING/PARTIAL)
# — это E.8 в Block E (agents/block_e/attribute_coverage.py), не здесь: тот же паттерн
# разделения, что у A.7 vertices (Block A, планирование) vs E.2 vertex_audit
# (Block E, аудит против финального текста).


class AttributeClass(int, Enum):
    """11 классов атрибутов центральной сущности (правило 3.12, таблица)."""

    COVERAGE = 1  # Покрытие (что входит)
    TRIGGER_CASE = 2  # Страховой/бонусный случай (когда срабатывает)
    PRICE = 3  # Цена / стоимость
    SIZE = 4  # Размер / страховая сумма — связано с 9.6 Consensus Check
    PERIOD = 5  # Период ожидания / срок действия — связано с 9.6 Consensus Check
    TERRITORY = 6  # Территория / ограничения
    CHANNELS = 7  # Партнёрская сеть / каналы
    EXCLUSIONS = 8  # Перечень случаев / исключения
    ACTIVATION = 9  # Срок обращения / условие активации — связано с формулами F1-F3
    ALGORITHM = 10  # Алгоритм действий — связано с формулами F1-F3
    DIFFERENCES = 11  # Отличия от альтернатив — закрывается GAP-типом 2 (правило 1.5)


ATTRIBUTE_CLASS_NAMES: dict[AttributeClass, str] = {
    AttributeClass.COVERAGE: "Покрытие (что входит)",
    AttributeClass.TRIGGER_CASE: "Страховой/бонусный случай (когда срабатывает)",
    AttributeClass.PRICE: "Цена / стоимость",
    AttributeClass.SIZE: "Размер / страховая сумма",
    AttributeClass.PERIOD: "Период ожидания / срок действия",
    AttributeClass.TERRITORY: "Территория / ограничения",
    AttributeClass.CHANNELS: "Партнёрская сеть / каналы",
    AttributeClass.EXCLUSIONS: "Перечень случаев / исключения",
    AttributeClass.ACTIVATION: "Срок обращения / условие активации",
    AttributeClass.ALGORITHM: "Алгоритм действий",
    AttributeClass.DIFFERENCES: "Отличия от альтернатив",
}


class AttributeMapRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attribute_class: AttributeClass
    value: NonEmptyStr = Field(..., description="Конкретное значение атрибута из источника (PFS/CSM/исследование)")
    source: str | None = Field(None, description="Откуда взято значение, напр. ссылка на PfsRow.parameter")


class BlockA12AttributeMap(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rows: list[AttributeMapRow] = Field(default_factory=list)

    @property
    def classes_present(self) -> set[AttributeClass]:
        return {r.attribute_class for r in self.rows}


# ---------------------------------------------------------------------------
# A.13 — Question Map (правило 1.4j, Question Phrase Extraction). Систематическая
# экстракция вопросов из GSC-хвостов (вопросительные слова) и заголовков
# конкурентов, оформленных как вопрос — код, не LLM (ТЗ 2.5: normalize/tokenize/
# classify по ключевым словам, та же природа эвристики, что heading_taxonomy.py).
#
# Правило по буквальному тексту также называет источниками PAA и "имплицитные
# вопросы" (long-tail, нормализуемые в вопрос) — оба НЕ реализованы здесь: PAA
# требует SERP-инструмента с отдельной PAA-колонкой, которой у bbbold.xlsx нет
# (тот же пробел, что и у a4_paa_map — см. докстринг pipeline.py), а имплицитная
# нормализация non-question хвостов в вопрос — эвристика, для которой в этом
# проходе нет обоснованного алгоритма (не путать угадывание с честной пометкой
# available=False). Два из четырёх источников правила — уже закрывают минимум
# норму "top-10 question phrases по impr" и дают реальному FAQ-строителю
# (agents/block_c/pipeline.py) не 3 generic-заглушки, а вопросы из спроса ниши.
# ---------------------------------------------------------------------------


class QuestionSource(str, Enum):
    GSC = "GSC"
    COMPETITOR_H2 = "Competitor H2"
    PAA = "PAA"


class QuestionRow(BaseModel):
    """6 столбцов правила 1.4j, target_h2_or_faq заполняется позже (Block B/C, план vs факт)."""

    model_config = ConfigDict(extra="forbid")

    question_id: NonEmptyStr = Field(..., description='"Q1", "Q2", ...')
    question_normalized: NonEmptyStr = Field(..., description='"как взять займ" -> "Как взять займ?"')
    source: QuestionSource
    impr_gsc: Annotated[int, Field(ge=0)] = 0
    answer_intent: str | None = Field(None, description="Из таксономии 9.1d (agents/block_e/heading_taxonomy.AnswerType)")
    target_h2_or_faq: str | None = None


class BlockA13QuestionMap(BaseModel):
    """Норма 1.4j: >=30 question phrases на странице среднего размера (informational, не enforced здесь)."""

    model_config = ConfigDict(extra="forbid")

    questions: list[QuestionRow] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# A.16 — Featured Snippets конкурентов (правило 9.5c, FS-зеркалирование), вход
# для метрики FSM.1 (9.12). Пассивная выгрузка из SERP (собирается коллектором
# без LLM) — сама метрика/сопоставление FS->H2 живёт в Block E
# (agents/block_e/fspe_aio_metrics.compute_fsm1), т.к. требует финального
# Skeleton, которого на этапе Block A ещё нет (тот же паттерн, что VertexRow.
# primary_h2 — план vs факт).
#
# Номер A.16, не A.13: канонический реестр артефактов мастер-промпта v6.6
# резервирует A.13 под Question Map (правило 1.4j — "A.7-A.12 + A.13 Question
# Map + A.14 Plural Map + A.15 IGS Function Map"). Секция сначала по ошибке
# получила номер A.13 (свободный на тот момент номер), переименована при
# добавлении настоящего A.13 Question Map, чтобы не путать нумерацию.
# ---------------------------------------------------------------------------


class FeaturedSnippetFormat(str, Enum):
    """Правило 9.5c: тип FS-блока по формату, определяет какой SA-шаблон зеркалировать."""

    TABLE = "table"  # F7
    LIST = "list"  # F8
    DEFINITION = "definition"  # F1-F5
    ALGORITHM = "algorithm"  # F1-F3
    QA_PAGE = "qa_page"  # F9


class FeaturedSnippetRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: NonEmptyStr
    domain: NonEmptyStr = Field(..., description="Домен, занимающий FS по этому запросу")
    snippet_text: NonEmptyStr = Field(..., description="text_bold конкурента, занявшего FS")
    impr: Annotated[int, Field(ge=0)] = 0
    fs_format: FeaturedSnippetFormat | None = Field(
        None, description="Определяется эвристикой по snippet_text (см. collector_serp.classify_fs_format), "
        "None если формат не удалось классифицировать"
    )


class BlockA16FeaturedSnippets(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rows: list[FeaturedSnippetRow] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Итоговый артефакт block_a.json
# ---------------------------------------------------------------------------


# Имя справочной строгой модели на секцию — подсказка для агентов/людей, что БЫЛО БЫ
# идеальной формой data, если источник есть и данные чистые. Не используется для
# автоматической валидации BlockAArtifact — см. докстринг файла.
SECTION_REFERENCE_SCHEMA: dict[str, str] = {
    "a1_gsc_axes": "BlockA1GscAxes (GscAxisRow[])",
    "a2_catalog": "BlockA2Catalog (TnClusterRow[])",
    "a3_citation_groups": "BlockA3CitationGroups (CitationGroupRow[])",
    "a4_paa_map": "BlockA4PaaMap (PaaQuestionRow[])",
    "a5_pfs": "BlockA5Pfs (PfsRow[])",
    "a6_csm": "BlockA6Csm (CsmCompetitorRow[])",
    "a7_vertices": "BlockA7Vertices (VertexRow[])",
    "a9_predicate_map": "BlockA9PredicateMap (VertexPredicateData[])",
    "a10_bold_families": "BlockA10BoldFamilies (BoldFamilyRow[])",
    "a11_gap_map": "BlockA11GapMap (h2_proposals: GapH2Proposal[2], fact_proposal: GapFactProposal)",
    "a12_attribute_map": "BlockA12AttributeMap (AttributeMapRow[])",
    "a13_question_map": "BlockA13QuestionMap (QuestionRow[])",
    "a16_featured_snippets": "BlockA16FeaturedSnippets (FeaturedSnippetRow[])",
    "a17_intent_coverage": "BlockA17IntentCoverage (matrix: IntentCoverageEntry[], page_intent_set: dict[intent_id, decision])",
}


class BlockAArtifact(BaseModel):
    """
    a1..a11 — FlexibleSection (см. common.py и докстринг модуля): форма `data` зависит
    от того, чем реально собран проект (GSC vs Wordstat vs кастомный SERP-парсер vs
    ничего). meta/niche_config/pivot_decision остаются строго типизированными —
    это аналитический вход, а не сырой экспорт инструмента.
    """

    model_config = ConfigDict(extra="forbid")

    meta: ArtifactMeta
    niche_config: NicheConfig
    pivot_decision: PivotDecision

    a1_gsc_axes: FlexibleSection = Field(default_factory=lambda: FlexibleSection(available=False))
    a2_catalog: FlexibleSection = Field(default_factory=lambda: FlexibleSection(available=False))
    a3_citation_groups: FlexibleSection = Field(default_factory=lambda: FlexibleSection(available=False))
    a4_paa_map: FlexibleSection = Field(default_factory=lambda: FlexibleSection(available=False))
    a5_pfs: FlexibleSection = Field(default_factory=lambda: FlexibleSection(available=False))
    a6_csm: FlexibleSection = Field(default_factory=lambda: FlexibleSection(available=False))
    a7_vertices: FlexibleSection = Field(default_factory=lambda: FlexibleSection(available=False))
    a9_predicate_map: FlexibleSection = Field(default_factory=lambda: FlexibleSection(available=False))
    a10_bold_families: FlexibleSection = Field(default_factory=lambda: FlexibleSection(available=False))
    a11_gap_map: FlexibleSection = Field(default_factory=lambda: FlexibleSection(available=False))
    a12_attribute_map: FlexibleSection = Field(default_factory=lambda: FlexibleSection(available=False))
    a13_question_map: FlexibleSection = Field(default_factory=lambda: FlexibleSection(available=False))
    a16_featured_snippets: FlexibleSection = Field(default_factory=lambda: FlexibleSection(available=False))
    a17_intent_coverage: FlexibleSection = Field(default_factory=lambda: FlexibleSection(available=False))

    @model_validator(mode="after")
    def _meta_block_is_a(self) -> "BlockAArtifact":
        if self.meta.block != PipelineBlock.A:
            raise ValueError("BlockAArtifact.meta.block должен быть PipelineBlock.A")
        return self

    @property
    def unavailable_sections(self) -> list[str]:
        """Секции, помеченные available=False — для отчёта/гейтов, не блокирует конструирование."""
        names = [
            "a1_gsc_axes", "a2_catalog", "a3_citation_groups", "a4_paa_map", "a5_pfs",
            "a6_csm", "a7_vertices", "a9_predicate_map", "a10_bold_families", "a11_gap_map",
            "a12_attribute_map", "a13_question_map", "a16_featured_snippets", "a17_intent_coverage",
        ]
        return [n for n in names if not getattr(self, n).available]
