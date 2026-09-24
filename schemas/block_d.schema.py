"""
Схема артефакта Блока D ("Триплеты + Page Roles", шаги 15-17 пайплайна 5.1c).

Источник правды — Master Prompt v6.6, Часть 3 (3.1-3.12) + правило 3.11 (Hallucination
Audit) + правило 9.9 (canonical predicates, извлечение данных для A.9 в Блоке A,
применение при аудите в Блоке D/E).

Таблица триплетов — 26 колонок (правило 3.1, буквальный порядок колонок взят из
примера заголовка таблицы в документе, раздел 9.3) + 27-я колонка Verified_Source
(правило 3.11, Hallucination Audit против PFS из Block A.5).

НЕ включено на этом этапе (осознанно, чтобы не фабриковать неподтверждённые данные):
  - Правило 3.12 "Entity Attribute Coverage" (11 классов атрибутов) — в изученной части
    документа встречается только ссылками ("полный атрибутный паспорт из 11 классов"),
    без перечисления самих 11 классов. Добавлять его нужно отдельным проходом по
    Master Prompt v6.6 (раздел про правило 3.12), а не додумывать состав классов.

Гейт D->E ("isImplicit главной сущности = false; >=3 канала для каждого high-PS
триплета; Verified_Source != UNVERIFIED") — в orchestrator/gates.py, не здесь.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from common import ArtifactMeta, NonEmptyStr, PipelineBlock, VerifiedSource

# ---------------------------------------------------------------------------
# Справочные enum'ы для колонок триплет-таблицы
# ---------------------------------------------------------------------------


class TripletType(str, Enum):
    """Колонка 10 — Type. 8 типов из 3.1 + COMPOUND (3.9) + NEGATIVE (2.6c, антифейк)."""

    DEFINITION = "DEFINITION"
    PROPERTY = "PROPERTY"
    MECHANICS = "MECHANICS"
    CONSTRAINT = "CONSTRAINT"
    CLASSIFICATION = "CLASSIFICATION"
    DIFFERENTIATION = "DIFFERENTIATION"
    TRUST = "TRUST"
    COMPOUND = "COMPOUND"
    NEGATIVE = "NEGATIVE"  # 2.6c: антифейк-маркеры фиксируются как negative-triplet


class TripletStatus(str, Enum):
    """Колонка 17 — Status (3.10)."""

    ASSERTION = "assertion"  # Top-12 high-PS, в основной клаузе
    SUPPORTING = "supporting"  # PS 5-7, в FAQ/comparison tables


class SentimentPolarity(str, Enum):
    """Колонка 18 — Sentiment Polarity."""

    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"
    CAUTIONARY = "cautionary"


class MentionChannel(str, Enum):
    """Колонка 21 — Mention Channels. 7 каналов упоминания (правило 3.5)."""

    TITLE = "TITLE"
    CONTENT = "CONTENT"
    META_CONTENT_TAG = "META_CONTENT_TAG"
    IMG_ALT_TAG = "IMG_ALT_TAG"
    ANCHOR_ONSITE = "ANCHOR_ONSITE"
    ANCHOR_OFFDOMAIN = "ANCHOR_OFFDOMAIN"
    URL = "URL"


class RussianCase(str, Enum):
    """Колонка 20 — Expected Case (ожидаемый падеж Object'а)."""

    NOMINATIVE = "nominative"
    GENITIVE = "genitive"
    DATIVE = "dative"
    ACCUSATIVE = "accusative"
    INSTRUMENTAL = "instrumental"
    PREPOSITIONAL = "prepositional"


class TrustedNameStatus(str, Enum):
    """5 категорий Alias Cluster (правило 3.7)."""

    TRUSTED_ALIAS = "Trusted Alias"  # confidence >= 0.6
    ALLCAPS_TRUSTED = "Allcaps Trusted"  # ФНС, БК, РФ
    STRONG_IDENTIFIER = "Strong Identifier"  # каноничное primary name
    DICTIONARY_TERM = "Dictionary Term"  # словарный термин ниши
    SURFACE_FORM = "Surface Form"  # confidence < 0.6, не для high-PS позиций


# Контролируемый словарь 22 предикатов (правило 3.6). Не Enum, а справочный набор:
# Predicate — свободный текст, потому что geo-overlay (8.4.1) легитимно расширяет
# этот список гео-предикатами ("обслуживает", "расположен в", "работает в",
# "доступен из"), и словарь ниши тоже может расширяться. Enum здесь запретил бы
# geo-overlay работать без правки схемы, что противоречит критерию приёмки ТЗ
# ("смена версии/добавление overlay-правила не требует правки схемы").
CONTROLLED_PREDICATES_RU: frozenset[str] = frozenset(
    {
        "является", "имеет", "включает", "состоит_из", "предоставляет", "активирует",
        "начисляется", "требует", "ограничен", "доступен_для", "применяется_к",
        "отличается_от", "регулируется", "подтверждается", "является_частью",
        "не_доступен_для", "не_требует", "не_начисляется_без", "не_возвращается_с",
        "не_действует_после", "должен_быть_в_диапазоне", "должен_проверять",
    }
)

GEO_OVERLAY_PREDICATES_RU: frozenset[str] = frozenset(
    {"обслуживает", "расположен_в", "работает_в", "доступен_из"}
)


# ---------------------------------------------------------------------------
# Триплет-таблица — 26 колонок (3.1) + Verified_Source, 27-я (3.11)
# ---------------------------------------------------------------------------


class TripletRow(BaseModel):
    """
    Порядок полей повторяет буквальный заголовок таблицы из документа (раздел 9.3):
    №, Subject, Canonical Entity, MID, KG Category, Trusted Aliases, Surface Forms,
    Predicate, Object, Type, PS, Salience, Topicality, Connectedness, Entity Confidence,
    Mention Confidence, Status, Sentiment Polarity, UD Pattern, Expected Case,
    Mention Channels, Heading Path, Best Realization Form, Provenance Text Span,
    Path Membership, Disambiguation Phrase [+ Verified_Source].
    """

    model_config = ConfigDict(extra="forbid")

    index: Annotated[int, Field(ge=1)] = Field(..., description="Колонка 1 — №")
    subject: NonEmptyStr
    canonical_entity: NonEmptyStr
    mid: str | None = Field(None, description="Knowledge Graph id /m/xxx или /g/xxx")
    kg_category: str | None = Field(None, description='напр. "/business/business_operation"')
    trusted_aliases: list[NonEmptyStr] = Field(default_factory=list)
    surface_forms: list[NonEmptyStr] = Field(default_factory=list)
    predicate: NonEmptyStr = Field(..., description="Из контролируемого словаря 3.6 (+ geo-overlay)")
    object: NonEmptyStr
    triplet_type: TripletType
    ps: Annotated[int, Field(ge=1, le=10)] = Field(..., description="Importance for topic")
    salience: Annotated[int, Field(ge=1, le=10)] | None = None
    topicality: Annotated[int, Field(ge=1, le=10)] | None = None
    connectedness: Annotated[int, Field(ge=1, le=10)] | None = None
    entity_confidence: Annotated[int, Field(ge=1, le=10)]
    mention_confidence: Annotated[int, Field(ge=1, le=10)]
    status: TripletStatus
    sentiment_polarity: SentimentPolarity
    ud_pattern: NonEmptyStr = Field(..., description='напр. "nsubj + cop + root"')
    expected_case: RussianCase | None = None
    mention_channels: list[MentionChannel] = Field(default_factory=list)
    heading_path: NonEmptyStr = Field(..., description="Ссылка на heading из block_b/block_c")
    best_realization_form: NonEmptyStr = Field(..., description="Конкретная реализация в тексте")
    provenance_text_span: str | None = Field(None, description="Кусок текста, из которого извлечён факт")
    path_membership: str | None = Field(None, description="Ссылка на PathChain.path_id")
    disambiguation_phrase: str | None = None

    # 27-я колонка, правило 3.11 (Hallucination Audit против PFS из A.5)
    verified_source: VerifiedSource = VerifiedSource.UNVERIFIED

    # Compound Triplets (3.9) — 8-й/9-й "тип предикатов", составные сущности
    is_compound: bool = False
    compound_components: list[NonEmptyStr] | None = Field(
        None, description='напр. ["Фрибет", "3000 ₽", "Винлайн"] для "Фрибет 3000 ₽ Винлайн"'
    )

    @property
    def is_high_ps(self) -> bool:
        return self.ps >= 8


# ---------------------------------------------------------------------------
# Page Roles (3.4) — 4 boolean-поля + 1 string, для главной сущности страницы
# ---------------------------------------------------------------------------


class PageRoles(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_ref: NonEmptyStr = Field(..., description="Главная сущность страницы (Entity Frame из A)")
    is_author: bool = False
    profile_url: str | None = None
    is_publisher: bool = False
    is_reference_page: bool = False
    is_implicit: bool = Field(
        False,
        description="ИЗБЕГАТЬ True: гейт D->E требует False (главная сущность в основном тексте)",
    )

    @property
    def disconnected_entity_check_passed(self) -> bool:
        """>= 1 из {isAuthor, isPublisher, isReferencePage}, иначе страница demoted (3.4)."""
        return self.is_author or self.is_publisher or self.is_reference_page


# ---------------------------------------------------------------------------
# Path chains — >=5 path-цепочек по 2-5 триплетов (раздел 9.3 чек-лист)
# ---------------------------------------------------------------------------


class PathChain(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path_id: NonEmptyStr
    triplet_indices: list[Annotated[int, Field(ge=1)]] = Field(..., min_length=2, max_length=5)
    description: str | None = None


# ---------------------------------------------------------------------------
# Anchor Triplets — onsite/offdomain (раздел 9.3)
# ---------------------------------------------------------------------------


class AnchorChannel(str, Enum):
    ONSITE = "onsite"
    OFFDOMAIN = "offdomain"


class AnchorTriplet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    triplet_index: Annotated[int, Field(ge=1)] = Field(..., description="Ссылка на TripletRow.index")
    channel: AnchorChannel
    anchor_text: NonEmptyStr
    target_url: str | None = None


# ---------------------------------------------------------------------------
# Итоговый артефакт block_d.json
# ---------------------------------------------------------------------------


class TextClaimCheck(BaseModel):
    """
    Числовая/именованная заявка, найденная НЕПОСРЕДСТВЕННО в сыром тексте
    пассажа (не в извлечённых triplet_generator'ом S-P-O) — правило 3.11
    ("Hallucination Audit против PFS") исторически проверяло только те 2-4
    факта на H2, которые модель САМА решила оформить как триплет; заявка, не
    попавшая ни в один триплет (или переживающая расхождение с ДРУГИМ разделом
    той же страницы), никогда не проверялась. См. find_text_claims/
    compute_verified_source_for_text в hallucination_audit.py — тот же
    буквальный substring-механизм, что и у triplet-проверки, не отдельная логика.
    """

    model_config = ConfigDict(extra="forbid")

    heading_path: NonEmptyStr
    claim_text: NonEmptyStr = Field(..., description="Буквальный фрагмент текста пассажа с числом/именем")
    verified_source: VerifiedSource = VerifiedSource.UNVERIFIED


class BlockDArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    meta: ArtifactMeta
    triplets: list[TripletRow] = Field(..., min_length=1)
    page_roles: PageRoles
    path_chains: list[PathChain] = Field(default_factory=list)
    anchor_triplets: list[AnchorTriplet] = Field(default_factory=list)
    text_claims: list[TextClaimCheck] = Field(default_factory=list)

    @model_validator(mode="after")
    def _meta_block_is_d(self) -> "BlockDArtifact":
        if self.meta.block != PipelineBlock.D:
            raise ValueError("BlockDArtifact.meta.block должен быть PipelineBlock.D")
        return self

    @model_validator(mode="after")
    def _unique_triplet_indices(self) -> "BlockDArtifact":
        # Структурная защита: индекс "№" обязан быть уникальным ключом строки —
        # без этого path_membership/anchor_triplets ссылки станут неоднозначными.
        # Это отличается от гейтов качества (isImplicit, Verified_Source и т.п.),
        # которые намеренно оставлены проверяемыми снаружи, а не блокирующими здесь.
        seen: set[int] = set()
        for t in self.triplets:
            if t.index in seen:
                raise ValueError(f"Повторяющийся индекс триплета №{t.index}")
            seen.add(t.index)
        return self

    @property
    def unverified_triplets(self) -> list[TripletRow]:
        return [t for t in self.triplets if t.verified_source == VerifiedSource.UNVERIFIED]

    @property
    def unverified_text_claims(self) -> list["TextClaimCheck"]:
        return [c for c in self.text_claims if c.verified_source == VerifiedSource.UNVERIFIED]

    @property
    def high_ps_triplets_missing_channels(self) -> list[TripletRow]:
        """
        high-PS триплеты с <3 mention channels — вход для гейта D->E (правило 3.5:
        "TITLE + CONTENT + один из META/ALT/ANCHOR_ONSITE" для high-PS триплета).

        "High-PS" здесь — Top-12 триплетов СТРАНИЦЫ по PS (правило 3.10: "Top-12
        (assertions) — в основной клаузе, в высоковесных каналах"), а не любой
        триплет с сырым ps>=8: triplet_generator_agent.py вызывается изолированно
        на каждый content-H2 (без контекста соседних пассажей, см. docstring
        pipeline.py) и не может знать, топ ли его триплеты для ВСЕЙ страницы —
        без постраничного ранжирования почти каждый вызов маркирует свои же
        факты как ps>=8, список раздувается до большинства триплетов страницы,
        и 3-канальное требование становится физически невыполнимым (Title и
        Meta — по одному короткому полю на всю страницу, не могут буквально
        вместить формулировки десятков разных триплетов).
        """
        top12_indices = {t.index for t in sorted(self.triplets, key=lambda t: (-t.ps, t.index))[:12] if t.is_high_ps}
        return [t for t in self.triplets if t.index in top12_indices and len(t.mention_channels) < 3]
