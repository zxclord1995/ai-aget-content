"""
Схема артефакта Блока E ("Защита + публикация", шаги 18-19 + FSPE consensus check,
пайплайн 5.1c).

Источник правды — Master Prompt v6.6:
  - 4-в-1 Яндекс-проверка (Шаг 18): цитатные группы (4.1, 4.1f), 4 BERT-поля (4.1c),
    sentence-based (4.1d), title-формула (4.1e).
  - Consensus check + 4-уровневая разметка риска (9.6, 9.6b) — блокирует публикацию
    при наличии факта высокого риска без верификации (Human Gate, ТЗ раздел 7).
  - Freshness / DateUnreliability, 5 типов дат (F-LEAK-1/2/3).
  - GAP checklist E.6 (правило 1.5, из A.11).
  - Vertex audit E.2 (правило 5.1g, аудит A.7 против текста).
  - Canonical predicate report E.4 (правило 9.9).
  - Score-based audit (правило 5.1i) — шкала 0/1/2 x вес, 7 слоёв L1-L5,L8,L9.
  - Structural baseline (5.1d) + product-YMYL (5.1f) + Decision Support (5.1h) checklist.
  - Financial checklist "50+ пунктов" (раздел 5.2) — представлен как открытый список
    ChecklistItem, а не как захардкоженный набор пунктов: конкретные формулировки
    правил переносятся в /rules/block_e_rules.md на следующем этапе ТЗ (раздел 4),
    здесь фиксируется только форма данных.

  - Attribute Coverage E.8 (правило 3.12, добавлено на Этапе 7) — аудит A.12 (Block A,
    планируемые значения 11 классов атрибутов) против финального текста Block C:
    COVERED/MISSING/PARTIAL по каждому классу, блокирует публикацию для YMYL при
    покрытии < 9 из 11.

Итоговое решение "публиковать / не публиковать" (гейт E->publish + Human Gate) —
код в orchestrator/gates.py, не Pydantic-валидатор. Здесь artifact должен оставаться
конструируемым и в "заблокированном" состоянии — иначе journal (5.1c) и
human_review/queue.py (ТЗ раздел 7) не смогут его обработать.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from common import (
    ArtifactMeta,
    ConsensusRiskLevel,
    DateRef,
    NonEmptyStr,
    OverlayFlags,
    PipelineBlock,
)

# ---------------------------------------------------------------------------
# (а) Цитатные группы — постгенеративная проверка (4.1f)
# ---------------------------------------------------------------------------


class CitationGroupAuditRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phrase: NonEmptyStr
    impr_sum: Annotated[int, Field(ge=0)]
    min_required: Annotated[int, Field(ge=0)]
    found_count: Annotated[int, Field(ge=0)] = 0
    headings_with_occurrence: list[str] = Field(
        default_factory=list,
        description=(
            "H2 content-пассажей (block_c.passages[].h2_ref), которые УЖЕ содержат "
            "хотя бы одно буквальное вхождение phrase — кандидаты на усиление, если "
            "фраза не закрыта (2026-09-21, для точечного retry_scope гейта E->publish "
            "вместо полной пересборки Block C, см. orchestrator/gates.py)."
        ),
    )

    @property
    def is_satisfied(self) -> bool:
        return self.found_count >= self.min_required


class CitationGroupsAudit(BaseModel):
    """Правило 4.1f: топ-15 биграмм + топ-15 триграмм из A.3, все 15+15 должны быть закрыты."""

    model_config = ConfigDict(extra="forbid")

    rows: list[CitationGroupAuditRow] = Field(..., max_length=30)

    @property
    def unsatisfied(self) -> list[CitationGroupAuditRow]:
        return [r for r in self.rows if not r.is_satisfied]

    @property
    def all_closed(self) -> bool:
        return len(self.unsatisfied) == 0


# ---------------------------------------------------------------------------
# (б) 4 BERT-поля Яндекса (4.1b, 4.1c)
# ---------------------------------------------------------------------------


class BertField(str, Enum):
    TITLE = "title"
    HEADINGS_H1_H2_60W = "headings_h1_h2_60w"
    FIRST_60W_CONTENT = "first_60w_content"
    META_DESCRIPTION = "meta_description"


class BertFieldCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: BertField
    text_excerpt: NonEmptyStr
    query_words_expected: list[NonEmptyStr] = Field(..., min_length=1)
    query_words_found: list[NonEmptyStr] = Field(default_factory=list)

    @property
    def all_words_present(self) -> bool:
        expected = {w.lower() for w in self.query_words_expected}
        found = {w.lower() for w in self.query_words_found}
        return expected.issubset(found)


class BertFieldsCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fields: list[BertFieldCheck] = Field(..., min_length=4, max_length=4)

    @property
    def all_4_fields_ok(self) -> bool:
        return all(f.all_words_present for f in self.fields)


# ---------------------------------------------------------------------------
# (в) Sentence-based проверка (4.1d)
# ---------------------------------------------------------------------------


class SentenceBasedCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    has_single_sentence_with_all_query_words: bool
    example_sentence: str | None = None


# ---------------------------------------------------------------------------
# (г) Title-формула (4.1e)
# ---------------------------------------------------------------------------


class TitleFormulaCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: NonEmptyStr
    length_chars: Annotated[int, Field(ge=1)]
    brand_in_first_third: bool
    capital_letters_ratio: Annotated[float, Field(ge=0, le=1)]

    @property
    def length_ok(self) -> bool:
        return 60 <= self.length_chars <= 70


class TitleAlignmentCheck(BaseModel):
    """
    Ф28 (SPEC-перестройка legalbet-text, §6C): Title, H1 и состав блоков должны
    описывать один и тот же объём темы. Если Title сужает тему словом, которого
    нет в H1 ("промокод ... для старых пользователей"), а контент этот срез не
    раскрывает — расхождение, блокер на приёмке (не просто warning, в отличие от
    большинства проверок этого модуля — правило в SPEC прямо названо блокером,
    найдено на негативном контроле как устойчивый дискриминант на обеих
    независимых проверках).
    """

    model_config = ConfigDict(extra="forbid")

    narrowing_markers: list[str] = Field(
        default_factory=list,
        description="Слова Title длиной >=4 символов, которых нет в H1 (после отсечения бренда за '|').",
    )
    uncovered_markers: list[str] = Field(
        default_factory=list,
        description="Подмножество narrowing_markers, которое не встречается ни в одном content-H2.",
    )

    @property
    def is_aligned(self) -> bool:
        return len(self.uncovered_markers) == 0


class TopicDriftReport(BaseModel):
    """
    AS8 Topic Drift Penalty (SPEC-перестройка legalbet-text): доля content-блоков,
    ушедших в смежную нишу (niche_config.niche.excluded_topics) — устойчивый
    дискриминант на обеих независимых негативных проверках SPEC, но НЕ
    откалиброван на данных этого пайплайна — WARNING, не блокер (тот же вывод,
    что уже у Ф28: непроверенный порог не заводится жёстким гейтом сразу).
    Упрощение: только словарь-блоклист смежных ниш, без второй части правила
    из плана ("сущности вне каталога, занимающие весь блок") — она требует
    более сложной атрибуции, чем оправдано для MVP этого пункта.
    """

    model_config = ConfigDict(extra="forbid")

    drifted_headings: list[str] = Field(default_factory=list)
    total_blocks: Annotated[int, Field(ge=0)] = 0

    @property
    def drift_ratio(self) -> float:
        return round(len(self.drifted_headings) / self.total_blocks, 4) if self.total_blocks else 0.0

    @property
    def is_ok(self) -> bool:
        return self.drift_ratio <= 0.29


class FourInOneYandexCheck(BaseModel):
    """Шаг 18 — 4-в-1 защита трафика под Яндекс, собирает (а)-(г)."""

    model_config = ConfigDict(extra="forbid")

    citation_groups: CitationGroupsAudit
    bert_fields: BertFieldsCheck
    sentence_based: SentenceBasedCheck
    title_formula: TitleFormulaCheck

    @property
    def all_passed(self) -> bool:
        return (
            self.citation_groups.all_closed
            and self.bert_fields.all_4_fields_ok
            and self.sentence_based.has_single_sentence_with_all_query_words
            and self.title_formula.length_ok
        )


# ---------------------------------------------------------------------------
# Consensus check + 4-уровневая разметка риска (9.6, 9.6b)
# ---------------------------------------------------------------------------


class ConsensusVerdict(str, Enum):
    FULL_CONSENSUS = "full_consensus"
    PARTIAL_CONSENSUS = "partial_consensus"
    OUTSIDE_CONSENSUS = "outside_consensus"


class ConsensusCheckRow(BaseModel):
    """Раздел E.2: «факт x вхождений в top-10 x вердикт x действие x риск»."""

    model_config = ConfigDict(extra="forbid")

    fact: NonEmptyStr
    occurrences_in_top10: Annotated[int, Field(ge=0)]
    verdict: ConsensusVerdict
    risk_level: ConsensusRiskLevel
    action: NonEmptyStr
    verified: bool = Field(
        False, description="Обязательно True для risk_level=HIGH перед публикацией"
    )

    @property
    def blocks_publication(self) -> bool:
        return self.risk_level == ConsensusRiskLevel.HIGH and not self.verified


class ConsensusCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rows: list[ConsensusCheckRow] = Field(default_factory=list)

    @property
    def blocking_facts(self) -> list[ConsensusCheckRow]:
        return [r for r in self.rows if r.blocks_publication]


# ---------------------------------------------------------------------------
# Freshness / DateUnreliability (F-LEAK-1/2/3, 5 типов дат Google)
# ---------------------------------------------------------------------------


class FreshnessDates(BaseModel):
    model_config = ConfigDict(extra="forbid")

    byline_date: DateRef
    semantic_date: DateRef = Field(..., description='напр. "на май 2026 года" в теле текста')
    last_significant_update: DateRef
    content_date: DateRef = Field(..., description="Дата контента из CMS")
    footer_date: DateRef | None = None

    new_h2_added_on_update: bool = Field(
        True, description="F-LEAK-1: при обновлении — новый H2 с датой, не замена синонимов"
    )
    author_schema_present: bool = False
    content_attributions: list[NonEmptyStr] = Field(
        default_factory=list, description='напр. "по данным ЦБ РФ", "согласно cbr.ru"'
    )

    @property
    def dates_declared_consistent(self) -> bool:
        """
        F-LEAK-3: bylineDate = semanticDate = lastSignificantUpdate. Сравнение по
        value (date), если у всех трёх задано; иначе неопределимо (None -> считаем
        несогласованным явно, чтобы гейт не пропустил незаполненные даты молча).
        """

        vals = [self.byline_date.value, self.semantic_date.value, self.last_significant_update.value]
        if any(v is None for v in vals):
            return False
        return vals[0] == vals[1] == vals[2]


# ---------------------------------------------------------------------------
# GAP checklist E.6 (правило 1.5, из A.11)
# ---------------------------------------------------------------------------


class ChecklistItemType(str, Enum):
    BLOCKING = "блокирующее"
    WARNING = "предупреждение"
    RECOMMENDATION = "рекомендация"


class GapChecklistItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_no: Annotated[int, Field(ge=1)]
    description: NonEmptyStr
    item_type: ChecklistItemType
    passed: bool | None = Field(None, description="None = ещё не проверено")


# ---------------------------------------------------------------------------
# Vertex audit E.2 (правило 5.1g)
# ---------------------------------------------------------------------------


class VertexAuditStatus(str, Enum):
    OK_PRIMARY_EXACT = "OK_PRIMARY_EXACT"
    OK_PRIMARY_MORPH = "OK_PRIMARY_MORPH"
    OK_ALT = "OK_ALT"
    WRONG_H2 = "WRONG_H2"
    MISSING = "MISSING"


class VertexAuditRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vertex: NonEmptyStr = Field(..., description="Ссылка на VertexRow.vertex из A.7")
    impr_sum: Annotated[int, Field(ge=0)]
    status: VertexAuditStatus
    found_in: str | None = None
    action: str | None = None


class VertexAudit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_core_impr: Annotated[int, Field(ge=0)]
    rows: list[VertexAuditRow] = Field(default_factory=list)

    @property
    def missing_impr_sum(self) -> int:
        return sum(r.impr_sum for r in self.rows if r.status == VertexAuditStatus.MISSING)

    @property
    def missing_impr_pct(self) -> float:
        if self.total_core_impr == 0:
            return 0.0
        return round(100 * self.missing_impr_sum / self.total_core_impr, 2)

    @property
    def blocks_publication(self) -> bool:
        """Правило 5.1g: MISSING >= 5% impr ядра блокирует публикацию."""
        return self.missing_impr_pct >= 5.0


# ---------------------------------------------------------------------------
# Canonical predicate report E.4 (правило 9.9)
# ---------------------------------------------------------------------------


class VertexCanonicalRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vertex: NonEmptyStr
    impr_rank: Annotated[int, Field(ge=1)] = Field(..., description="Ранг вершины по impr, 1 = top")
    canonical_groups_covered: Annotated[int, Field(ge=0, le=3)]
    gap_predicate_used: bool = False

    @property
    def is_top7(self) -> bool:
        return self.impr_rank <= 7

    @property
    def satisfies_norm(self) -> bool:
        """Top-7: >=2/3 canonical (блокирующее). Top-8..15: >=1/3 (предупреждение)."""
        if self.is_top7:
            return self.canonical_groups_covered >= 2
        return self.canonical_groups_covered >= 1


class CanonicalPredicateReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rows: list[VertexCanonicalRow] = Field(default_factory=list)

    @property
    def top7_blocking_failures(self) -> list[VertexCanonicalRow]:
        return [r for r in self.rows if r.is_top7 and not r.satisfies_norm]


# ---------------------------------------------------------------------------
# Score-based audit (правило 5.1i) — 7 слоёв, шкала 0/1/2 x вес
# ---------------------------------------------------------------------------


class ScoreLayer(str, Enum):
    L1_STRUCTURE = "L1"
    L2_CHUNK = "L2"
    L3_TRIPLETS = "L3"
    L4_BERT_YANDEX = "L4"
    L5_PIPELINE = "L5"
    L8_GEO = "L8"
    L9_PASSAGE = "L9"


class QualityThreshold(str, Enum):
    CRITICAL = "Critical"
    WEAK = "Weak"
    MEDIUM = "Medium"
    STRONG = "Strong"
    VERY_STRONG = "Very Strong"


# Границы порогов (5.1i): 0-39 / 40-54 / 55-69 / 70-84 / 85-100.
_QUALITY_THRESHOLD_BOUNDS: tuple[tuple[int, int, QualityThreshold], ...] = (
    (0, 39, QualityThreshold.CRITICAL),
    (40, 54, QualityThreshold.WEAK),
    (55, 69, QualityThreshold.MEDIUM),
    (70, 84, QualityThreshold.STRONG),
    (85, 100, QualityThreshold.VERY_STRONG),
)


def classify_score(score_pct: float) -> QualityThreshold:
    """Чистая функция классификации score_pct -> порог качества (5.1i). Не валидатор."""

    for lo, hi, label in _QUALITY_THRESHOLD_BOUNDS:
        if lo <= score_pct <= hi:
            return label
    return QualityThreshold.VERY_STRONG if score_pct > 100 else QualityThreshold.CRITICAL


class LayerScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    layer: ScoreLayer
    applicable: bool = Field(True, description="False для L8, если is_geo_page=False (N/A)")
    score_pct: Annotated[float, Field(ge=0, le=100)] | None = None
    top_issues: list[NonEmptyStr] = Field(default_factory=list, max_length=3)

    @property
    def status(self) -> QualityThreshold | None:
        if not self.applicable or self.score_pct is None:
            return None
        return classify_score(self.score_pct)

    @property
    def target_pct(self) -> float:
        """Целевой порог публикации: 80% для L5 (блокирующее), 75% для остальных."""
        return 80.0 if self.layer == ScoreLayer.L5_PIPELINE else 75.0

    @property
    def meets_target(self) -> bool | None:
        if not self.applicable or self.score_pct is None:
            return None
        return self.score_pct >= self.target_pct


class ScoreBasedAudit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    layers: list[LayerScore] = Field(default_factory=list)

    @property
    def overall_score_pct(self) -> float | None:
        applicable = [l for l in self.layers if l.applicable and l.score_pct is not None]
        if not applicable:
            return None
        return round(sum(l.score_pct for l in applicable) / len(applicable), 2)


# ---------------------------------------------------------------------------
# Structural baseline / product-YMYL / Decision Support checklist (5.1d/5.1f/5.1h)
# ---------------------------------------------------------------------------


class StructuralBaselineChecklist(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_ymyl: bool = False
    baseline_4_sections_present: dict[str, bool] = Field(
        default_factory=dict,
        description="Ключи: FAQ / Методология / Ответственная игра / Источники (5.1d)",
    )
    product_ymyl_3_h2_present: dict[str, bool] = Field(
        default_factory=dict,
        description="Ключи: comparison / pros_cons / support_contacts (5.1f, если применимо)",
    )
    decision_support_2_h2_present: dict[str, bool] = Field(
        default_factory=dict,
        description="Ключи: when_not_to_take / scenario_table (5.1h, если применимо)",
    )

    @property
    def missing_required_baseline(self) -> list[str]:
        """5.1d: FAQ/Методология/Отв.игра (когда применимо) — всегда обязательны для YMYL."""
        if not self.is_ymyl:
            return []
        return [name for name, present in self.baseline_4_sections_present.items() if not present]


# ---------------------------------------------------------------------------
# Attribute Coverage E.8 (правило 3.12, 11 классов атрибутов) — добавлено Этап 7
# ---------------------------------------------------------------------------


class AttributeCoverageStatus(str, Enum):
    COVERED = "COVERED"
    PARTIAL = "PARTIAL"
    MISSING = "MISSING"


class AttributeCoverageRow(BaseModel):
    """
    Одна строка E.8: класс атрибута (1-11, из A.12) x куда внесён x статус. value
    здесь — то же планируемое значение из A.12, для трассируемости отчёта; сам
    аудит COVERED/MISSING/PARTIAL считает код (agents/block_e/attribute_coverage.py)
    буквальным поиском value в финальном тексте Block C, не эта модель.
    """

    model_config = ConfigDict(extra="forbid")

    attribute_class: Annotated[int, Field(ge=1, le=11)]
    value: NonEmptyStr
    location: str | None = Field(None, description="H2/FAQ-вопрос/таблица, где найдено значение")
    status: AttributeCoverageStatus


class AttributeCoverageCheck(BaseModel):
    """
    E.8: "Из 11 классов атрибутов покрыто >= 9 (для YMYL)" — блокирующее (3.12,
    таблица чек-листа). Если A.12 (Block A) недоступна на проекте — rows остаётся
    пустым и blocks_publication всегда False (нечего аудировать, не наша выдумка;
    тот же паттерн non-blocking-when-unavailable, что у gate_a_to_b).
    """

    model_config = ConfigDict(extra="forbid")

    is_ymyl: bool = False
    rows: list[AttributeCoverageRow] = Field(default_factory=list)

    @property
    def covered_count(self) -> int:
        return sum(1 for r in self.rows if r.status == AttributeCoverageStatus.COVERED)

    @property
    def blocks_publication(self) -> bool:
        if not self.is_ymyl or not self.rows:
            return False
        return self.covered_count < 9


# ---------------------------------------------------------------------------
# Общий чек-лист (раздел 5.2, "50+ пунктов" / 5.1i E.9 / 5.1c+ E.23 план вхождений)
# ---------------------------------------------------------------------------


class ChecklistItem(BaseModel):
    """
    Открытая форма для финального чек-листа. Конкретные ~50-97 пунктов (в зависимости
    от версии/overlay) переносятся построчно из мастер-промпта в /rules/block_e_rules.md
    на Этапе 1 ТЗ следующим проходом — здесь фиксируется только форма данных.
    """

    model_config = ConfigDict(extra="forbid")

    item_id: NonEmptyStr = Field(..., description='напр. "5.2-title-length" или "E.9-3"')
    category: NonEmptyStr
    description: NonEmptyStr
    item_type: ChecklistItemType
    passed: bool | None = None
    notes: str | None = None


# ---------------------------------------------------------------------------
# Human Gate (ТЗ раздел 7, из 9.6b) и итоговый статус публикации
# ---------------------------------------------------------------------------


class PublicationStatus(str, Enum):
    DRAFT = "draft"
    READY = "ready"
    READY_BLOCKED = "ready_blocked"  # ТЗ раздел 7: "готова, заблокирована"
    PUBLISHED = "published"


class HumanGateStatus(str, Enum):
    NOT_REQUIRED = "not_required"
    PENDING_VERIFICATION = "pending_verification"
    VERIFIED = "verified"
    REJECTED = "rejected"


class HumanGate(BaseModel):
    """
    Активируется точечно на конкретный claim (ConsensusCheckRow с risk_level=HIGH,
    verified=False) — не на всю страницу целиком (ТЗ раздел 7).
    """

    model_config = ConfigDict(extra="forbid")

    status: HumanGateStatus = HumanGateStatus.NOT_REQUIRED
    blocking_fact_refs: list[NonEmptyStr] = Field(
        default_factory=list, description="Ссылки на ConsensusCheckRow.fact, требующие проверки"
    )
    reviewer: str | None = None
    resolved_at: str | None = None


# ---------------------------------------------------------------------------
# Итоговый артефакт block_e.json
# ---------------------------------------------------------------------------


class BlockEArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    meta: ArtifactMeta
    active_overlays: OverlayFlags = Field(default_factory=OverlayFlags)

    four_in_one_yandex_check: FourInOneYandexCheck
    title_alignment: TitleAlignmentCheck = Field(default_factory=TitleAlignmentCheck)
    topic_drift: TopicDriftReport = Field(default_factory=TopicDriftReport)
    consensus_check: ConsensusCheck
    freshness: FreshnessDates
    gap_checklist: list[GapChecklistItem] = Field(default_factory=list)
    vertex_audit: VertexAudit
    canonical_predicate_report: CanonicalPredicateReport
    score_audit: ScoreBasedAudit
    structural_baseline_checklist: StructuralBaselineChecklist
    attribute_coverage: AttributeCoverageCheck = Field(default_factory=AttributeCoverageCheck)
    # Ф27 (SPEC-перестройка legalbet-text): одно и то же число под одним словом-
    # риск-термом ("17 букмекеров" в лиде vs "13 букмекеров" в теле) — до 2026-09-24
    # находилось hallucination_audit.find_inconsistent_counts(), но результат никуда
    # не попадал типизированно и не блокировал публикацию. Пусто = страница
    # непротиворечива. Заполняется в aggregator.py, блокирует в gate_e_to_publish.
    internal_consistency: list[str] = Field(default_factory=list)
    # "site-wide fact confidence" (SPEC-перестройка legalbet-text, fact_library/
    # consistency.py) — та же идея, что internal_consistency, но сверка идёт не
    # внутри одной страницы, а с каноном fact_library/<vertical>/. WARNING в
    # gate_e_to_publish, не блокер: буквальный поиск predicate_label по подстроке
    # не проверен на реальных прогонах этого пайплайна (та же осторожность,
    # что уже применена к Ф28/AS8/анти-AI словарям).
    library_consistency: list[str] = Field(default_factory=list)
    final_checklist: list[ChecklistItem] = Field(default_factory=list)

    human_gate: HumanGate = Field(default_factory=HumanGate)
    publication_status: PublicationStatus = PublicationStatus.DRAFT

    @model_validator(mode="after")
    def _meta_block_is_e(self) -> "BlockEArtifact":
        if self.meta.block != PipelineBlock.E:
            raise ValueError("BlockEArtifact.meta.block должен быть PipelineBlock.E")
        return self

    @model_validator(mode="after")
    def _human_gate_consistency(self) -> "BlockEArtifact":
        # Структурная согласованность статусов, а не бизнес-гейт: если публикация
        # уже помечена published, human_gate не может одновременно требовать проверки.
        if (
            self.publication_status == PublicationStatus.PUBLISHED
            and self.human_gate.status == HumanGateStatus.PENDING_VERIFICATION
        ):
            raise ValueError(
                "publication_status=published несовместим с human_gate.status=pending_verification"
            )
        return self

    @property
    def blocking_consensus_facts(self) -> list[ConsensusCheckRow]:
        return self.consensus_check.blocking_facts
