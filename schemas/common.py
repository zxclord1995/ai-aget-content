"""
Общие типы для всех артефактов пайплайна block_a..block_e.

Источник правды: Master Prompt v6.6 (раздел 5.1c — 5-блочный пайплайн A→B→C→D→E).
Ничего из этого файла не калибрует пороги и не содержит логику гейтов —
гейты (blocking conditions) реализуются отдельно в orchestrator/gates.py (Этап 2 ТЗ).
Этот файл — только структуры данных, переиспользуемые двумя и более блоками,
чтобы block_a..block_e.schema.py не дублировали одни и те же enum'ы.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# Блок-идентификаторы пайплайна (5.1c)
# ---------------------------------------------------------------------------


class PipelineBlock(str, Enum):
    A = "A"
    B = "B"
    C = "C"
    D = "D"
    E = "E"


class PageType(str, Enum):
    """
    Влияет на нормы объёма/структуры (5.1e V4, 5.1f, bold-anchor overlay, 9.6e,
    v8.2 LITE п.3.1/6.4). Перенесено сюда из block_a.schema.py (Этап "нормы по
    типу страницы"), чтобы page_type мог путешествовать в ArtifactMeta через ВСЕ
    блоки B-E — норма числа H2 (Block B) и объёма текста (Block E) считаются не
    в Block A, а там, где есть Skeleton/финальный текст, но само значение
    page_type задаётся один раз в NicheConfig (Block A) и больше не пересчитывается.
    """

    NICHE = "niche"
    PILLAR = "pillar"
    HUB = "hub"


class ArtifactMeta(BaseModel):
    """
    Служебный заголовок, который несёт каждый артефакт block_a..block_e.json.

    Нужен для journal/significant-update требования правила 5.1c:
    "Это даёт явный journal для significant update: при ревизии страницы через
    90 дней понятно, что и где менялось." А также для правила 5.1c "Что нельзя":
    "Нельзя «пройти» Блок без артефакта-файла" — meta.block + meta.revision
    дают код возможность проверить, что артефакт реально существует и с какой
    версии правил он собран.
    """

    model_config = ConfigDict(extra="forbid")

    page_slug: str = Field(
        ..., description="Путь страницы, ключ проекта, напр. /bk/fonbet/promokod/"
    )
    block: PipelineBlock
    revision: Annotated[int, Field(ge=1)] = Field(
        1, description="Номер ревизии артефакта этого блока для этой страницы"
    )
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    master_prompt_version: str = Field(
        "v6.6",
        description=(
            "Версия мастер-промпта, по которой собран артефакт. "
            "v6.6 — базовая архитектура пайплайна (5.1c). Патчи v7.3/v8.2 "
            "учитываются через overlay-флаги в NicheConfig, а не через смену "
            "этой версии."
        ),
    )
    retry_of_revision: Annotated[int, Field(ge=1)] | None = Field(
        None,
        description="Если это повтор после gate-fail — номер ревизии, которую откатили",
    )
    page_type: PageType | None = Field(
        None,
        description="Скопировано из NicheConfig.niche.page_type (Block A) — travels через B-E "
        "для норм объёма/структуры, зависящих от типа страницы (niche/pillar/hub)",
    )


class GateStatus(str, Enum):
    """
    Итог прохождения блокирующего условия выхода из блока (раздел 5.1c).
    Гейт-фейл — штатный сценарий машины состояний, не exception (ТЗ, 2.1).
    Сама логика вычисления гейта живёт в orchestrator/gates.py, не здесь.
    """

    PASSED = "passed"
    FAILED = "failed"
    BLOCKED_HUMAN_REVIEW = "blocked_human_review"  # правило 9.6b: high-risk facts


# ---------------------------------------------------------------------------
# Уровни риска / verified source — переиспользуются в Block D (3.11) и Block E (9.6b)
# ---------------------------------------------------------------------------


class VerifiedSource(str, Enum):
    """Колонка 27 триплет-таблицы (правило 3.11, Hallucination Audit)."""

    OSL = "OSL"  # Official Source Layer, confidence 1.0
    SERP_3_PLUS = "SERP-3+"  # встречается в ≥3 конкурентах, confidence 0.9
    SERP_1_2 = "SERP-1-2"  # встречается в 1-2 сниппетах, confidence 0.7
    OWN = "OWN"  # эксклюзив, допустим только если PS>=0.85 и isAuthor=true
    UNVERIFIED = "UNVERIFIED"  # блокирует переход D->E (правило 3.11)


class ConsensusRiskLevel(str, Enum):
    """4-уровневая разметка риска фактов вне консенсуса (правило 9.6b)."""

    UNIQUE_TRUST = "unique_trust"  # ✓ не блокирует
    LOW = "low"  # ⚠ не блокирует
    MEDIUM = "medium"  # ⚠ не блокирует, но TODO в Блоке E
    HIGH = "high"  # ✗ БЛОКИРУЕТ публикацию до верификации


# ---------------------------------------------------------------------------
# 8 fan-out осей (Часть 1.6 / Шаг 3 раздела 5.1) — переиспользуются в Block A и Block B
# ---------------------------------------------------------------------------


class FanOutAxisType(str, Enum):
    DEFINITIONAL = "definitional"
    COMPARATIVE = "comparative"
    PROCEDURAL = "procedural"
    CONDITIONAL = "conditional"
    RESTRICTIVE = "restrictive"
    QUANTITATIVE = "quantitative"
    TRUST = "trust"
    NEXT_STEP = "next_step"


# ---------------------------------------------------------------------------
# Классификация осей по матрице impr x competitor coverage (правило 1.4h)
# ---------------------------------------------------------------------------


class AxisClass1_4h(str, Enum):
    """7 классов правила 1.4h. Используется в Block A (A.1) и Block B (Skeleton V1)."""

    GLOBAL_TOPIC = "GLOBAL_TOPIC"  # impr>=5% И coverage<=2/4 -> растворить в H1/LEAD
    MANDATORY_H2 = "MANDATORY_H2"  # impr>=5% И coverage>=3/4 -> обязательный H2
    MANDATORY_MID = "MANDATORY_MID"  # impr 1-5% И coverage>=3/4 -> H2 или H3
    NICHE_DIFFERENTIATOR = "NICHE_DIFFERENTIATOR"  # impr>=2% И coverage<=2/4
    KEEP_CONVERSION = "KEEP_CONVERSION"  # impr<2% И coverage>=3/4 -> обязателен
    OPTIONAL = "OPTIONAL"  # impr 1-3% И coverage=2/4 -> H3 или FAQ
    FAQ_ONLY = "FAQ_ONLY"  # impr<1% И coverage<3/4 -> только FAQ


# ---------------------------------------------------------------------------
# Формулы пассажей F1-F9 (раздел 9.1) — переиспользуются в Block B (Skeleton) и Block C
# ---------------------------------------------------------------------------


class PassageFormula(str, Enum):
    F1 = "F1"  # Императив + Бренд + Промокод + Сумма + Условие
    F2 = "F2"  # Бренд + Событие + Действие + Результат
    F3 = "F3"  # Описание + Условие + Процесс + Сроки
    F4 = "F4"  # Списочный (перечисление БК / категорий)
    F5 = "F5"  # Условный / Причинный
    F6 = "F6"  # Catalog с суммами (текст-каталог)
    F7 = "F7"  # Table Pattern (HTML-таблица)
    F8 = "F8"  # Bullet List Pattern (маркированный список)
    F9 = "F9"  # Voted Carousel (QAPage Schema)


class PassageFormat(str, Enum):
    """
    Целевой ФОРМАТ вывода пассажа (в отличие от F1-F9 — те про синтаксис atomic
    answer). Решается до генерации (agents/block_c/passage_context.decide_passage_format)
    и передаётся писателю как явное ограничение: разнообразие формата — главный
    рычаг против «сплошной прозы одинаковой формы» во всех H2.
    """

    PROCEDURE = "procedure"  # цель одной строкой + нумерованные императивные шаги; hook не нужен
    OPTIONS_LIST = "options_list"  # ответ одной строкой + маркированный список вариантов/источников, от лучшего к худшему
    COMPARISON_TABLE = "comparison_table"  # ответ одной строкой + tables (<=5 колонок, <=7 строк), минимум прозы
    MARKET_TABLE = "market_table"  # ответ одной строкой + tables (2 колонки: Показатель|Значение) — один субъект, не набор вариантов (2026-09-30, разнообразие форм таблиц)
    DIAGNOSTIC_TABLE = "diagnostic_table"  # intro + tables (2 колонки: Причина|Что делать), без процентов (2.4c) — не только структурная роль 5.1j, любой content-H2 "почему не работает/не начислили"
    SHORT_DEFINITION = "short_definition"  # 1 плотный абзац (<=3 предложений), без hook
    SCENARIO = "scenario"  # «если X — то Y» списком коротких пар условие→итог
    NARRATIVE = "narrative"  # обычная проза: atomic answer + (опц.) hook + развитие — дефолт/fallback


# ---------------------------------------------------------------------------
# Общие примитивы
# ---------------------------------------------------------------------------

ImprWeightPct = Annotated[
    float,
    Field(ge=0, le=100, description="Доля impr-веса оси/группы от суммы ядра, в процентах"),
]

NonEmptyStr = Annotated[str, Field(min_length=1)]

# Доля покрытия конкурентами формата N/4 (0..4 из 4 проанализированных конкурентов).
# Хранится как числитель; знаменатель (число конкурентов) фиксируется в CSM.competitor_count.
CompetitorCoverageCount = Annotated[int, Field(ge=0)]


class BoldAnchorStatus(str, Enum):
    """Bold-anchor overlay (патч v7.3/v8.2 поверх A.10/B.5)."""

    DESIGNED = "designed"
    IN_TEXT = "в тексте"
    PUBLISHED = "опубликовано"
    CONFIRMED_IN_SERP = "подтверждено в SERP"


class BoldAnchorSource(str, Enum):
    OWN_WORKING_ANCHOR = "свой работающий якорь"
    COMPETITOR_SKELETON = "скелет конкурента"
    NEW_FORMULA = "новая формула"


class OverlayFlags(BaseModel):
    """
    Минимальный набор флагов активных overlay-модулей, который артефакты блоков
    B/C/D/E носят с собой, не импортируя целиком NicheConfig из block_a.schema.py
    (файл называется с точкой в имени по структуре ТЗ раздел 4, поэтому его нельзя
    импортировать обычным `import block_a.schema` — см. docstring block_a.schema.py).
    Значения переносятся 1:1 из NicheConfig.niche при сборке артефакта блоком-агентом.
    """

    model_config = ConfigDict(extra="forbid")

    is_geo_page: bool = False
    optimize_for_aio: bool = False
    use_bold_anchor_overlay: bool = False


class FlexibleSection(BaseModel):
    """
    Гибкий контейнер для секций артефактов, чья сырая форма зависит от инструмента
    и не всегда доступна на проекте (напр. GSC-выгрузка vs кастомный SERP-парсер vs
    Wordstat vs вообще ничего). Решение по итогам обсуждения формата block_a.json:
    вместо строгих колонок на уровне контракта — свободный `data` + метаданные о том,
    откуда данные и есть ли они вообще. Рядом со многими такими секциями в
    block_a.schema.py оставлена справочная строгая Pydantic-модель (напр. GscAxisRow) —
    её можно опционально использовать через `SomeRow.model_validate(row)` для проектов,
    где данные чистые, но это не enforced на уровне артефакта.

    Компромисс, который это создаёт: числовые/счётные гейт-проверки (ТЗ 2.5 — "любая
    проверка, сводимая к счёту, реализуется в коде") для секций с FlexibleSection не
    может полагаться на гарантированные имена полей — validator в orchestrator/gates.py
    обязан сам аккуратно доставать значения из `data` (напр. `row.get("impr_pct")`),
    с обработкой отсутствующих/разноимённых ключей, а не просто `row.impr_pct`.
    """

    model_config = ConfigDict(extra="forbid")

    available: bool = Field(
        True, description="False = источник данных для этой секции недоступен на проекте"
    )
    source: str | None = Field(
        None,
        description='Инструмент/происхождение данных, напр. "gsc_ui_export", '
        '"bbbold_serp_tool", "wordstat", "manual", "legalbet_performance_export"',
    )
    schema_hint: str | None = Field(
        None, description="Имя справочной строгой модели в этом файле, если данные под неё похожи"
    )
    data: Any = Field(
        None, description="Произвольная форма: list[dict], dict, что угодно от коллектора/агента"
    )
    notes: str | None = None


class SourceUrl(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str
    domain: str


class DateRef(BaseModel):
    """Универсальная обёртка для '4-в-1'-подобных дат, использующих месяц/год текстом."""

    model_config = ConfigDict(extra="forbid")

    value: date | None = None
    raw_text: str | None = Field(
        None, description="Как дата записана в тексте, напр. 'на май 2026 года'"
    )


# GateResult.retry_scope при откате E->C (4.1f, orchestrator/gates.py) кодирует
# ПАРЫ (heading, недостающая фраза) как одну строку "heading :: phrase" — сам
# retry_scope типизирован как list[str] (общий контракт со всеми блоками, см.
# GateResult.retry_scope в orchestrator/gates.py), но Block C, в отличие от
# Block D (retry_scope = просто heading_path), должен знать НЕ ТОЛЬКО какой
# пассаж перегенерировать, но и ЧТО именно в нём поправить — иначе повторный
# вызов writer'а был бы слепым ре-роллом (см. обсуждение с оператором
# 2026-09-21: "второй промт на регенерацию не должен выглядеть как первый").
# Разделитель " :: " выбран как маловероятная подстрока в заголовках H2/
# GSC-фразах (в отличие от одиночных ":" — встречается в заголовках вида
# "FAQ: ...").
CITATION_RETRY_SCOPE_SEP = " :: "

# Тот же "heading :: payload"-формат (CITATION_RETRY_SCOPE_SEP), но payload —
# конкретное замечание passage_auditor'а по стилю (правило 2.15, императивы вне
# двух допустимых случаев), не недостающая цитатная фраза. Префикс отличает два
# вида retry_scope-записей друг от друга при разборе в agents/block_c/pipeline.py
# (2026-09-21, по запросу оператора — gate_c_to_d.правило 2.15 сделано блокирующим,
# точечная правка тем же revise_passage-механизмом, что и цитатные группы, не
# отдельный параллельный retry_scope-тип).
NATURALNESS_RETRY_TAG = "[2.15] "

# Тот же "heading :: payload" формат — payload — конкретная заявка (число/сумма/
# счёт сущностей), не подтверждённая ни PFS, ни >=1 сохранённой страницей
# конкурента (правило 3.11, hallucination_audit.find_text_claims/
# compute_verified_source_for_text) — теперь проверяется не только для 2-4
# триплетов на H2, но и по сырому тексту пассажа целиком (2026-09-21, по запросу
# оператора — "есть странные расхождения в тексте, не только триплеты"). В
# отличие от NATURALNESS_RETRY_TAG (retry_step=9, тот же Block C), эта причина
# приходит из gate_d_to_e (retry_step=8, Block D откатывает на Block C — сама
# заявка не может исправиться перегенерацией Block D, там нет LLM-вызова, который
# бы менял текст пассажа).
UNVERIFIED_FACT_RETRY_TAG = "[3.11] "
