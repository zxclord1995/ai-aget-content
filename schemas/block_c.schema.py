"""
Схема артефакта Блока C ("Пассажи", шаги 8-14 пайплайна 5.1c).

Источник правды — Master Prompt v6.6, Часть 2 (2.1-2.8b) + 9.9 (canonical predicates,
применение в Блоке C) + 5.1d/5.1f/5.1h (обязательные секции, тексты которых пишутся
здесь, хотя структура уже задана в Block B).

"Аудит каждого пассажа по 7 критериям" (артефакт BlockC.xlsx, раздел 5.1c) реализован
как PassageAuditCriteria с 7 явными полями:
  1. atomic_answer      — 2.2
  2. hook                — 2.3 (обязателен для top-3 H2)
  3. bm25tp_anchor        — 2.2b
  4. citation_groups      — 2.2c (буквальные вхождения биграмм/триграмм из A.3)
  5. thematic_environment — 2.5b (±10w, 3+ тематических слова из T1-Tn)
  6. snippet_sentence_score — 9.1c, формула 0.8*query_coverage + 0.2*phrase_bonus
  7. antipattern          — 2.6b (чужие промокоды/бренды)

Гейт C->D ("каждый пассаж имеет Snippet Sentence Score >= 0.9") — в orchestrator/gates.py.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from common import ArtifactMeta, NonEmptyStr, OverlayFlags, PassageFormat, PassageFormula, PipelineBlock

# ---------------------------------------------------------------------------
# Критерий 1 — Atomic answer (2.2)
# ---------------------------------------------------------------------------


class AtomicAnswerCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: NonEmptyStr = Field(..., description="Первое предложение H2/H3")
    word_count: Annotated[int, Field(ge=1)]
    has_number_or_fact: bool
    has_brand: bool


# ---------------------------------------------------------------------------
# Критерий 2 — Hook (2.3)
# ---------------------------------------------------------------------------


class HookCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_required: bool = Field(..., description="True для top-3 H2 по impr")
    present: bool
    hook_text: str | None = None


# ---------------------------------------------------------------------------
# Критерий 3 — BM25TP-якорь (2.2b)
# ---------------------------------------------------------------------------


class Bm25TpAnchorCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gsc_axis_ref: NonEmptyStr = Field(..., description="Ссылка на GscAxisRow.axis_name из A.1")
    anchor_sentence: str | None = None
    vertex_words_max_gap: Annotated[int, Field(ge=0)] | None = Field(
        None, description="Макс. расстояние между словами вершины в якоре (норма <=3)"
    )
    axis_word_distance_from_vertex: Annotated[int, Field(ge=0)] | None = Field(
        None, description="Расстояние осевого слова от ближайшего слова вершины (норма <=5)"
    )
    thematic_words_in_10w: Annotated[int, Field(ge=0)] = 0


# ---------------------------------------------------------------------------
# Критерий 4 — Цитатные группы (2.2c), буквальные вхождения по A.3
# ---------------------------------------------------------------------------


class CitationGroupOccurrence(BaseModel):
    """
    Минимумы буквальных вхождений по impr-весу (правило 4.1f):
    >=10000 impr -> >=5, 1000-10000 -> >=3, 500-1000 -> >=2, 200-500 -> >=1.
    min_required здесь — переносимое значение, не пересчитывается схемой.
    """

    model_config = ConfigDict(extra="forbid")

    phrase: NonEmptyStr
    impr_sum: Annotated[int, Field(ge=0)]
    min_required: Annotated[int, Field(ge=0)]
    found_count: Annotated[int, Field(ge=0)] = 0

    @property
    def is_satisfied(self) -> bool:
        return self.found_count >= self.min_required


# ---------------------------------------------------------------------------
# Критерий 5 — Окружение ключа в ±10w тематическими словами (2.5b)
# ---------------------------------------------------------------------------


class ThematicEnvironmentCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    keyword_occurrence: NonEmptyStr = Field(..., description="Вхождение ключа, вокруг которого считаем")
    thematic_words_found: list[NonEmptyStr] = Field(
        default_factory=list, description="Слова из каталога T1-Tn (A.2), найденные в ±10w"
    )

    @property
    def is_satisfied(self) -> bool:
        return len(self.thematic_words_found) >= 3


# ---------------------------------------------------------------------------
# Критерий 6 — Snippet Sentence Score (9.1c)
# ---------------------------------------------------------------------------


class SnippetSentenceScoreCheck(BaseModel):
    """Score = 0.8 * query_coverage + 0.2 * phrase_bonus."""

    model_config = ConfigDict(extra="forbid")

    query_coverage: Annotated[float, Field(ge=0, le=1)]
    phrase_bonus: Annotated[float, Field(ge=0, le=1)]

    @property
    def score(self) -> float:
        return round(0.8 * self.query_coverage + 0.2 * self.phrase_bonus, 4)


# ---------------------------------------------------------------------------
# Критерий 7 — Антипаттерны (2.6b)
# ---------------------------------------------------------------------------


class AntipatternCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    competitor_promo_codes_mentioned: Annotated[int, Field(ge=0)] = Field(
        0, description="Норма: строго 0"
    )
    competitor_brands_in_comparison_context: Annotated[int, Field(ge=0)] = Field(
        0, description="Норма: 5-15, только в сравнительном контексте"
    )
    competitor_brands_outside_comparison: Annotated[int, Field(ge=0)] = Field(
        0, description="Норма: строго 0"
    )


# ---------------------------------------------------------------------------
# Canonical predicate coverage на уровне пассажа (9.9, применение в Блоке C)
# ---------------------------------------------------------------------------


class CanonicalPredicateStatus(str, Enum):
    OK_CANONICAL = "OK_CANONICAL"
    MISSING_CANONICAL = "MISSING_CANONICAL"
    WRONG_CONTEXT = "WRONG_CONTEXT"
    MISSING_VERTEX_BUT_WORDS_PRESENT = "MISSING_VERTEX_BUT_WORDS_PRESENT"


class CanonicalPredicateCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vertex: NonEmptyStr = Field(..., description="Ссылка на VertexRow.vertex из A.7")
    canonical_groups_covered: list[str] = Field(default_factory=list)
    status: CanonicalPredicateStatus
    gap_predicate_used: str | None = None


# ---------------------------------------------------------------------------
# Пассаж — итоговая единица аудита "по 7 критериям"
# ---------------------------------------------------------------------------


class PassageAuditCriteria(BaseModel):
    model_config = ConfigDict(extra="forbid")

    atomic_answer: AtomicAnswerCheck
    hook: HookCheck
    bm25tp_anchor: Bm25TpAnchorCheck
    citation_groups: list[CitationGroupOccurrence] = Field(default_factory=list)
    thematic_environment: list[ThematicEnvironmentCheck] = Field(default_factory=list)
    snippet_sentence_score: SnippetSentenceScoreCheck
    antipattern: AntipatternCheck
    naturalness_issues: list[str] = Field(
        default_factory=list,
        description=(
            "Замечания passage_auditor'а по стилю ([R] Naturalness Checks), напр. приказной тон вне "
            "двух допустимых случаев (2.15) — цитируют номер правила буквально в скобках, gate_c_to_d "
            "ищет по нему '2.15' для точечного retry_scope, см. orchestrator/gates.py.gate_c_to_d"
        ),
    )


class Passage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    h2_ref: NonEmptyStr = Field(..., description="Ссылка на SkeletonRow.heading из block_b.json")
    formula_used: PassageFormula | None = None
    passage_format: PassageFormat | None = Field(
        None, description="Целевой формат вывода, выбранный до генерации (passage_context.decide_passage_format)"
    )
    text: NonEmptyStr
    audit: PassageAuditCriteria
    canonical_predicate: CanonicalPredicateCheck | None = None


# ---------------------------------------------------------------------------
# Lead (Шаг 8, формула 2.1)
# ---------------------------------------------------------------------------


class LeadPassage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: NonEmptyStr
    contains_main_gsc_axis_anchor: bool = Field(
        ..., description="2.1: lead содержит BM25TP-якорь главной GSC-оси (>=30% impr)"
    )
    numbers_count: Annotated[int, Field(ge=0)] = 0
    brands_count: Annotated[int, Field(ge=0)] = 0


# ---------------------------------------------------------------------------
# FAQ (2.5)
# ---------------------------------------------------------------------------


class FaqQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: NonEmptyStr
    answer: NonEmptyStr
    closes_fanout_axis: str | None = None
    is_repeat_of_body: bool = False


class FaqBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    questions: list[FaqQuestion] = Field(..., min_length=3, max_length=8)


# ---------------------------------------------------------------------------
# Таблицы как retrieval-units (2.4)
# ---------------------------------------------------------------------------


class TableType(str, Enum):
    MARKET = "market"
    COMPARISON = "comparison"
    DECISION = "decision"
    DIAGNOSTIC = "diagnostic"


class TableCell(BaseModel):
    """Ячейка таблицы. Объединяет текст и флаг «жирный/заголовок»."""

    model_config = ConfigDict(extra="forbid")

    text: NonEmptyStr
    is_header: bool = False


class TableRow(BaseModel):
    """Строка таблицы — список ячеек, порядок соответствует col_count."""

    model_config = ConfigDict(extra="forbid")

    cells: list[TableCell] = Field(..., min_length=1)


class TableBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_type: TableType
    heading: str | None = None
    row_count: Annotated[int, Field(ge=1)]
    col_count: Annotated[int, Field(ge=2)]
    rows: list[TableRow] = Field(
        default_factory=list,
        description="Реальное содержимое таблицы (заголовки + ячейки), заполняется когда "
        "таблицу сгенерировал passage_writer LLM (2.4). Если пусто — таблица собрана только "
        "из спецификации Block B (product_ymyl_5_1f, decision_support_5_1h) без текста ячеек "
        "— известный пробел, см. pipeline.py.",
    )


# ---------------------------------------------------------------------------
# Антифейк-маркеры (2.6c, формат 2.6d)
# ---------------------------------------------------------------------------


class AntifakeMarkerClass(str, Enum):
    NOT_EXIST = "X_не_существует"
    NOT_ISSUED_FOR_AUDIENCE = "X_не_выдаётся_для_аудитории"
    NOT_WORK_CONDITION = "X_не_работает_условие"


class AntifakeConstruction(str, Enum):
    """Правило 2.6d: только эти 2 конструкции допустимы в публикуемом тексте."""

    HISTORICAL_REFERENCE = "A_историческая_ссылка"
    MECHANISM_EXPLANATION = "B_объяснение_механики"


class AntifakeMarker(BaseModel):
    model_config = ConfigDict(extra="forbid")

    marker_class: AntifakeMarkerClass
    construction: AntifakeConstruction
    statement: NonEmptyStr
    paa_cluster_ref: str | None = None
    is_atomic_first_sentence: bool = Field(
        ..., description="Должен быть atomic answer первого предложения H2/FAQ"
    )
    snippet_sentence_score: Annotated[float, Field(ge=0, le=1)] = Field(
        ..., description="Норма >=0.95"
    )
    references_query_statistics: bool = Field(
        False, description="Запрещено правилом 2.6d — должно быть False"
    )
    names_third_party_channel: bool = Field(
        False, description="Запрещено правилом 2.6d — должно быть False"
    )


# ---------------------------------------------------------------------------
# 6 стратегических мест — принцип "не спамить" (2.7b)
# ---------------------------------------------------------------------------


class StrategicPlace(str, Enum):
    TITLE = "title"
    H1 = "H1"
    LEAD = "lead"
    FIRST_H2_OF_SECTION = "first_h2_of_section"
    ONE_FAQ_ANSWER = "one_faq_answer"
    META_DESCRIPTION = "meta_description"


class StrategicPlaceCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    place: StrategicPlace
    query_words_present_once: bool


# ---------------------------------------------------------------------------
# Baseline-секции — текстовое наполнение (5.1d/5.1f), структура задана в Block B
# ---------------------------------------------------------------------------


class BaselineSectionContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section_type: NonEmptyStr = Field(..., description="Ссылка на BaselineSectionType из block_b")
    text: NonEmptyStr
    word_count: Annotated[int, Field(ge=1)]


# ---------------------------------------------------------------------------
# Технические метки (правило 2.8) — не должны попадать в публикуемый текст
# ---------------------------------------------------------------------------

# Regex-паттерны из правила 2.8, буквально: если хотя бы один находит совпадение —
# публикация блокируется. Сама проверка (regex.search) — код гейта, не схемы;
# здесь фиксируется только список и итоговый флаг.
TECHNICAL_MARKER_PATTERNS: tuple[str, ...] = (
    r"\(Формула F\d",
    r"H\d+-\d+:",
    r"\(правило \d",
    r"\(GLOBAL_TOPIC\)",
    r"\(MANDATORY",
    r"\(NICHE",
    r"\(KEEP",
)


class TechnicalMarkersCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_clean: bool
    matched_patterns: list[str] = Field(default_factory=list)


class EditorReviewSummary(BaseModel):
    """
    Итог финального прохода "главреда" (editor_agent.py, 1 LLM-вызов на всю
    собранную статью) — персистится в артефакте, а не только печатается как
    warning-строка (см. agents/block_c/pipeline.py). Добавлено 2026-09-17:
    editor реально возвращал severity="major" со внятным описанием структурной
    проблемы почти на КАЖДОМ реальном прогоне (H2 в случайном порядке,
    смысловые дубли между H2, оторванные друг от друга тематически близкие
    разделы) — но до этой правки это никак не влияло на гейт C->D: severity
    существовал только внутри EditorReport, уходил в текстовый warning и
    терялся, гейт проверял только countable-критерии (аудит пассажей,
    антипаттерны), структуру статьи целиком не проверял никто. Оператор,
    увидевший реальный черновик, прямо сказал "структура текста кал" — то же
    самое редактор уже писал текстом в каждом прогоне, просто это никого не
    останавливало.
    """

    model_config = ConfigDict(extra="forbid")

    severity: str = Field(..., description="'ok' | 'minor' | 'major' — как есть из EditorReport")
    overall_assessment: str


# ---------------------------------------------------------------------------
# Итоговый артефакт block_c.json
# ---------------------------------------------------------------------------


class TocEntry(BaseModel):
    """
    Правило 9.14 (tocScore): для Pillar-страниц 10+ H2 — TOC с anchor-ссылками,
    id-атрибуты которых содержат main-ключ, а не "section-3". anchor_id строится
    кодом (slugify заголовка), не спрашивается у модели — countable (ТЗ 2.5).
    """

    model_config = ConfigDict(extra="forbid")

    heading: NonEmptyStr
    anchor_id: NonEmptyStr


class BlockCArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    meta: ArtifactMeta
    active_overlays: OverlayFlags = Field(default_factory=OverlayFlags)

    title: NonEmptyStr = Field(..., description="4.1e: 60-70 символов, бренд в первой трети")
    meta_description: NonEmptyStr = Field(..., description="4.1b: 140-160 символов")
    h1: NonEmptyStr

    lead: LeadPassage
    passages: list[Passage] = Field(..., min_length=1)
    faq: FaqBlock
    tables: list[TableBlock] = Field(default_factory=list)
    antifake_markers: list[AntifakeMarker] = Field(default_factory=list)
    baseline_sections: list[BaselineSectionContent] = Field(default_factory=list)
    toc: list[TocEntry] = Field(
        default_factory=list,
        description="Непусто, только когда page_type=pillar И content-H2 >= 10 (правило 9.14 tocScore)",
    )

    strategic_places: list[StrategicPlaceCheck] = Field(default_factory=list)
    technical_markers: TechnicalMarkersCheck
    page_level_antipattern: AntipatternCheck
    editor_review: EditorReviewSummary | None = Field(
        None, description="None, если editor не передан раннеру (см. EditorReviewSummary)"
    )

    @model_validator(mode="after")
    def _meta_block_is_c(self) -> "BlockCArtifact":
        if self.meta.block != PipelineBlock.C:
            raise ValueError("BlockCArtifact.meta.block должен быть PipelineBlock.C")
        return self

    # --- Информационные (не блокирующие) свойства для чек-листов Блока E ---
    # Норма длины title (4.1e, 60-70 симв.) и meta (4.1b, 140-160 симв.) — это пункты
    # финального чек-листа Блока E (validators/title_goldmine.py по структуре ТЗ раздел 4),
    # не структурный инвариант Block C. Черновик с "неправильной" длиной должен оставаться
    # представимым как объект, иначе гейт/чек-лист не сможет его проверить и залогировать
    # причину retry. Поэтому здесь — только computed-свойства, без raise.

    @property
    def title_length_ok_4_1e(self) -> bool:
        return 60 <= len(self.title) <= 70

    @property
    def meta_description_length_ok_4_1b(self) -> bool:
        return 140 <= len(self.meta_description) <= 160
