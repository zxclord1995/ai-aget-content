"""
Генератор baseline / 5.1f / 5.1h строк Skeleton — шаблонный код, НЕ LLM (ТЗ 2.5).

Заголовки этих разделов почти фиксированы правилами 5.1d/5.1f/5.1h — варьируется
только название продукта/бренда, что не требует семантического суждения модели,
только подстановки. skeleton_builder_agent.py (LLM) строит ТОЛЬКО content-H2 из
осей A.1/A.11 — эти строки к нему не относятся.

Реальное наполнение этих секций (текст таблицы сценариев, буллеты "когда не
стоит брать" и т.д.) — задача Блока C, не Блока B: здесь строится только
Skeleton-строка (заголовок + роль + позиция), как того требует ТЗ ("Skeleton H2",
Шаг 6 раздела 5.1), а не содержимое.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from fact_library import generator_feed as fl_generator_feed_mod
from fact_library import normalize as fl_normalize_mod
from fact_library import store as fl_store_mod
from schemas import block_a as A
from schemas import block_b as B

_GAMBLING_VERTICALS = {"беттинг", "гэмблинг", "казино", "ставки"}

# pivot -> склонение для маски правила 5.1j ("Почему {бренд} не начисляет {pivot}")
_FAILURE_DIAGNOSIS_PIVOTS = {A.ProductPivot.BONUS, A.ProductPivot.FREEBET, A.ProductPivot.PROMOKOD}


def _resolve_brand_name(niche_config: "A.NicheConfig") -> str | None:
    """
    Тот же подход, что agents/block_a/pipeline.py::_resolve_fact_library_entity —
    сопоставляем сущность из entity_frame.main_entity со слагами реальных брендов
    в fact_library (library/<vertical>/<slug>/), не дублируем брендовое имя как
    отдельное поле NicheConfig, которого в схеме нет. None -> страница без
    привязки к конкретному бренду (используется generic "букмекер" в маске 5.1j).
    """
    vertical, raw_entity = fl_generator_feed_mod.derive_target(niche_config)
    if not raw_entity:
        return None
    raw_slug = fl_normalize_mod.entity_slug(raw_entity)
    for candidate in fl_store_mod.list_entities(vertical):
        if candidate is not None and fl_normalize_mod.entity_slug(candidate) in raw_slug:
            return candidate
    return None


def build_baseline_rows(niche_config: "A.NicheConfig", start_number: int) -> list["B.SkeletonRow"]:
    """Правило 5.1d: FAQ + Методология всегда для YMYL; Отв.игра — только гэмблинг/финансы."""
    if not niche_config.niche.is_ymyl:
        return []

    product = niche_config.entity_frame.main_entity
    n = start_number
    rows = [
        B.SkeletonRow(number=n, heading="Часто задаваемые вопросы", role=B.SkeletonSectionRole.BASELINE),
        B.SkeletonRow(
            number=n + 1, heading=f"Методология проверки {product}", role=B.SkeletonSectionRole.BASELINE
        ),
    ]
    n += 2

    if niche_config.niche.vertical.strip().lower() in _GAMBLING_VERTICALS:
        rows.append(
            B.SkeletonRow(number=n, heading="Ответственная игра", role=B.SkeletonSectionRole.BASELINE)
        )
        n += 1

    rows.append(B.SkeletonRow(number=n, heading="Источники", role=B.SkeletonSectionRole.BASELINE))
    return rows


def build_product_ymyl_rows(niche_config: "A.NicheConfig", start_number: int) -> list["B.SkeletonRow"]:
    """Правило 5.1f: 3 доп. content-H2 для product-YMYL страниц с pivot."""
    if not niche_config.niche.is_ymyl or niche_config.niche.product_pivot == A.ProductPivot.NONE:
        return []

    product = niche_config.entity_frame.main_entity
    n = start_number
    return [
        B.SkeletonRow(
            number=n, heading=f"Сравнение {product} с другими вариантами",
            role=B.SkeletonSectionRole.PRODUCT_COMPARISON,
        ),
        B.SkeletonRow(
            number=n + 1, heading=f"Преимущества и недостатки {product}", role=B.SkeletonSectionRole.PROS_CONS
        ),
        B.SkeletonRow(
            number=n + 2, heading="Служба поддержки и контакты", role=B.SkeletonSectionRole.SUPPORT_CONTACTS
        ),
    ]


def build_decision_support_rows(niche_config: "A.NicheConfig", start_number: int) -> list["B.SkeletonRow"]:
    """
    Правило 5.1h: Decision Support H2 для product/коммерческих страниц.

    2026-09-26 (прямой запрос оператора, после реального прогона
    legalbet_freebet_bez_depozita): секция DECISION_SCENARIOS ("Таблица
    сценариев выбора") исключена НАВСЕГДА, не только для этого проекта — у неё
    никогда не было реального источника данных (decision_support_5_1h.
    scenario_table нигде в пайплайне не заполняется, а outline_builder
    вызывается ДО того, как эта строка попадает в skeleton, — content_brief/
    must_use_facts для неё гарантированно пустые на каждом прогоне). Без
    единого факта и без единой инструкции писатель заполнял её тем, что модели
    ассоциируется со "сценариями выбора" в беттинге вообще (кэшаут у других
    брендов) — контентом, не относящимся к теме страницы. Решение оператора —
    не чинить генератор данных для нового раздела, а перестать его обещать.
    B.SkeletonSectionRole.DECISION_SCENARIOS остаётся в схеме намеренно (не
    ломать старые чекпойнты/тесты), просто ни одна строка больше не получает
    эту роль.
    """
    if niche_config.niche.product_pivot == A.ProductPivot.NONE:
        return []

    return [B.SkeletonRow(number=start_number, heading="Когда не стоит брать", role=B.SkeletonSectionRole.DECISION_WHEN_NOT)]


def build_failure_diagnosis_rows(niche_config: "A.NicheConfig", start_number: int) -> list["B.SkeletonRow"]:
    """
    Правило 5.1j (rules/block_b_rules.md, добавлено 2026-09-30 по прямому запросу
    оператора): один обязательный H2 "Почему {бренд/букмекер} не начисляет
    {pivot}" для pivot ∈ {бонус, фрибет, промокод}. Содержание берётся из
    niche_generic фактов DISPUTE_RESOLUTION/LICENSE/REGULATION (agents/block_c/
    pipeline.py фильтрует key_facts по ним для этой роли) — у секции есть
    реальный источник данных, в отличие от DECISION_SCENARIOS (см. докстринг
    build_decision_support_rows выше), поэтому решение code-guarantee, не
    просьба к LLM попробовать написать такой раздел самому.
    """
    if niche_config.niche.product_pivot not in _FAILURE_DIAGNOSIS_PIVOTS:
        return []

    pivot = niche_config.niche.product_pivot.value
    brand = _resolve_brand_name(niche_config)
    subject = brand if brand else "букмекер"
    return [
        B.SkeletonRow(
            number=start_number, heading=f"Почему {subject} не начисляет {pivot}",
            role=B.SkeletonSectionRole.FAILURE_DIAGNOSIS,
        )
    ]


def assemble_full_skeleton(
    content_rows: list["B.SkeletonRow"], niche_config: "A.NicheConfig"
) -> list["B.SkeletonRow"]:
    """
    Порядок по правилу 5.1f: content-H2 (уже упорядочены LLM) -> 5.1f (3 шт.) ->
    5.1j (1 шт., failure_diagnosis) -> 5.1h (2 шт.) -> baseline (5.1d). Все
    строки перенумеровываются сквозно.
    """
    # start_number=1 — placeholder, все номера ниже перезаписываются сквозной
    # нумерацией; реальный номер каждой строки не имеет значения до финального прохода.
    ymyl_rows = build_product_ymyl_rows(niche_config, start_number=1)
    failure_diagnosis_rows = build_failure_diagnosis_rows(niche_config, start_number=1)
    decision_rows = build_decision_support_rows(niche_config, start_number=1)
    baseline_rows = build_baseline_rows(niche_config, start_number=1)

    ordered = list(content_rows) + ymyl_rows + failure_diagnosis_rows + decision_rows + baseline_rows
    return [row.model_copy(update={"number": i + 1}) for i, row in enumerate(ordered)]


_BASELINE_TYPE_PREFIXES: list[tuple[str, "B.BaselineSectionType"]] = [
    ("часто задаваемые вопросы", B.BaselineSectionType.FAQ),
    ("методология проверки", B.BaselineSectionType.METHODOLOGY),
    ("ответственная игра", B.BaselineSectionType.RESPONSIBLE_GAMING),
    ("источники", B.BaselineSectionType.SOURCES),
]


def infer_baseline_section_entries(full_skeleton: list["B.SkeletonRow"]) -> list["B.BaselineSectionEntry"]:
    """
    Обратный маппинг BASELINE-строк full_skeleton (заголовки строит build_baseline_rows()
    выше, по фиксированным префиксам правила 5.1d) в B.BlockBArtifact.baseline_sections —
    Block C (agents/block_c/pipeline.py) читает именно это поле, а не role==BASELINE
    напрямую, чтобы знать section_type. До этой функции build_block_b_artifact() не
    заполнял baseline_sections вовсе (оставался default_factory=list), из-за чего
    Block C молча пропускал генерацию Методологии/Отв.игры/Источников на прогонах через
    scripts/run_pipeline.py — единственный прежний источник этого маппинга был инлайновый
    _infer_baseline_type() в scripts/run_end_to_end_legalbet_bookmakers_hub.py, который не
    подключён к общему пути (и обслуживал только 1 конкретный ручной прогон).
    """
    entries: list["B.BaselineSectionEntry"] = []
    for row in full_skeleton:
        if row.role != B.SkeletonSectionRole.BASELINE:
            continue
        h = row.heading.strip().lower()
        section_type = next((st for prefix, st in _BASELINE_TYPE_PREFIXES if h.startswith(prefix)), None)
        if section_type is None:
            continue
        entries.append(
            B.BaselineSectionEntry(section_type=section_type, heading=row.heading, is_present=True, required=True)
        )
    return entries
