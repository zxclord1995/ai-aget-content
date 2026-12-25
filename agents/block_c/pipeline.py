"""
Пайплайн Блока C: block_a.json + block_b.json -> lead_writer (LLM, 1 вызов) +
passage_writer (LLM, 1 вызов на content-H2/FAQ-вопрос/non-FAQ baseline-секцию) ->
counters.py (код, 6 из 7 критериев PassageAuditCriteria) + passage_auditor (LLM,
batch-вызов на группу пассажей, только текст — без метаданных, ТЗ 2.4) ->
BlockCArtifact -> gate C->D.

Прямое продолжение agents/block_b/pipeline.py: вход — BlockBArtifact (Skeleton +
роли строк), плюс тот же BlockAArtifact, из которого Block B уже брал оси/вершины
(факты/бренды/тематический каталог здесь нужны заново — Block B их не переносил).

Дизайн-решения, зафиксированные здесь (а не в схеме, т.к. это не структурные
инварианты, а конкретные выборы этого пайплайна):

  - Цитатные группы (2.2c) считаются буквальными вхождениями по ВСЕМУ собранному
    тексту страницы (lead+пассажи+FAQ+baseline), а не изолированно на пассаж —
    правило 4.1f формулирует минимумы вхождений на уровне страницы, не секции.
    Поэтому один и тот же список CitationGroupOccurrence присваивается audit
    каждого пассажа (см. _CITATION_GROUPS_NOTE ниже).
  - FAQ-вопросы берутся из A.4 (PAA-карта, приоритет — прямой сигнал спроса),
    затем добираются из A.13 Question Map (правило 1.4j: GSC-вопросы + вопросы-
    заголовки конкурентов, отсортировано по impr), пока не наберётся limit=8.
    Если ни A.4, ни A.13 не дали хотя бы 3 вопросов (схема FaqBlock требует
    min_length=3), список дополняется generic-заглушками на основе target_query —
    это явный fallback для проектов без GSC/конкурентов вообще, не подмена
    реального спроса ниши, когда он есть.
  - hook.present в итоговом артефакте — это (countable: есть 2-е предложение) AND
    (semantic: passage_auditor подтвердил, что оно работает как hook). Так и
    задумано в docstring counters.py: countable часть — код, "работает ли как
    hook" — отдельный LLM-вызов без общего контекста с генератором.
  - canonical_predicate каждого пассажа оставлен None: постраничная агрегация
    canonical predicate coverage (9.9) уже описана как отдельный артефакт в
    schemas/block_e.schema.py (CanonicalPredicateReport) — она агрегирует по
    всей странице, а не по одному пассажу, поэтому и живёт в Блоке E.
  - antifake_markers оставлены пустыми: построение валидного маркера (2.6c/2.6d)
    требует сопоставления с PAA-мифом + negative-triplet экстракции — отдельная
    подсистема, не входящая в lead/passage/auditor агентов этого этапа. Явно
    зафиксированный пробел, не тихая заглушка.
  - Таблицы (2.4) собираются только там, где структура уже гарантирована Block B
    (product_ymyl_5_1f, decision_support_5_1h.scenario_table) — реверс-инжиниринг
    произвольных market/catalog-таблиц из неструктурированного текста пассажа
    сюда не входит (нет table-writer агента в списке файлов ТЗ).
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import competitor_coverage_agent as competitor_coverage_agent_mod
import counters as counters_mod
from block_a import pipeline as block_a_pipeline_mod
from block_d import hallucination_audit as hallucination_audit_mod
from block_d import triplet_generator_agent as triplet_generator_agent_mod
import editor_agent as editor_agent_mod
import lead_writer_agent as lead_writer_agent_mod
import homonym_check as homonym_check_mod
import opposition_candidates as opposition_candidates_mod
import passage_auditor_agent as passage_auditor_agent_mod
import passage_context as passage_context_mod
import passage_writer_agent as passage_writer_agent_mod
import redundancy as redundancy_mod
from fact_library import store as fl_store_mod

from schemas import block_a as A
from schemas import block_b as B
from schemas import block_c as C
from schemas.common import (
    CITATION_RETRY_SCOPE_SEP, NATURALNESS_RETRY_TAG, UNVERIFIED_FACT_RETRY_TAG, PipelineBlock,
)

from orchestrator import gates as gates_mod

_FALLBACK_FAQ_TEMPLATES: tuple[str, ...] = (
    "Что такое {q}?",
    "Как получить {q}?",
    "Актуален ли {q} сейчас?",
    "Есть ли ограничения у {q}?",
    "Где взять {q} официально?",
)

# H2 из Skeleton, у которых генерируется собственный текст (не только спецификация
# таблицы). Вынесено на уровень модуля — используется и при сборке sibling_briefs,
# и в цикле генерации ниже.
_STRUCTURAL_ROLES = frozenset({
    B.SkeletonSectionRole.PRODUCT_COMPARISON, B.SkeletonSectionRole.PROS_CONS,
    B.SkeletonSectionRole.SUPPORT_CONTACTS, B.SkeletonSectionRole.DECISION_WHEN_NOT,
    B.SkeletonSectionRole.DECISION_SCENARIOS, B.SkeletonSectionRole.FAILURE_DIAGNOSIS,
})

# Прокидывать ли a3_citation_groups в промпт passage_writer как ориентир (см.
# _distribute_citation_phrases ниже) — включено 2026-09-17 по прямому запросу
# оператора, ПОСЛЕ реального кейса: гейт E->publish (правило 4.1f) проверяет
# буквальные вхождения citation groups по ВСЕЙ странице ПОСТФАКТУМ, писатель о
# списке не знал и не старался его закрыть — 25 из 30 фраз даже полностью
# чистого, естественного списка (после фикса citation_group_builder.py) не
# набирали нужного числа вхождений, гейт откатывал Block C целиком на каждый
# ретрай (см. orchestrator/gates.py retry_step=8 у большинства E->publish
# проверок — они не сводимы к конкретному пассажу, поэтому единственный способ
# снизить частоту таких ретраев — не чинить их постфактум, а снизить вероятность
# провала заранее). Иначе устроено так же, как ENFORCE_SNIPPET_SENTENCE_SCORE
# в orchestrator/gates.py — один флаг, чтобы откатить одной строкой, если
# качество текста пострадает (риск: писатель может начать вписывать фразы менее
# естественно ради их наличия — инструкция в build_passage_user_content явно
# просит НЕ жертвовать связностью, антипаттерн-гейт 2.9 такое всё равно ловит).
INJECT_CITATION_TARGETS_INTO_PASSAGE_WRITER = True


def _distribute_citation_phrases(
    citation_rows: list[dict], headings: list[str], *, per_heading: int = 3,
) -> dict[str, list[str]]:
    """
    Round-robin, не "все 30 фраз в каждый промпт": топ-15 биграмм + топ-15
    триграмм (уже отсортированы по impr в citation_group_builder.py) раздаются
    по content-H2 по кругу, самые частотные — первым H2 по порядку скелета
    (обычно они и самые заметные тематически). per_heading=3 — не жёсткая
    гарантия покрытия (модель пишет "где уместно", не обязана использовать
    все), а разумный верхний предел токенов промпта на раздел.
    """
    phrases = [r["phrase"] for r in citation_rows if isinstance(r.get("phrase"), str) and r["phrase"].strip()]
    if not phrases or not headings:
        return {}
    result: dict[str, list[str]] = {h: [] for h in headings}
    for i, phrase in enumerate(phrases):
        heading = headings[i % len(headings)]
        if len(result[heading]) < per_heading:
            result[heading].append(phrase)
    return result

# Формат вывода для структурных H2 предопределён ролью (2.4/5.1f/5.1h), эвристику
# по заголовку тут не применяем — сравнение и сценарии выбора всегда таблицей
# (2026-09-26, по прямому запросу оператора: skeleton_builder называет этот раздел
# буквально "Таблица сценариев выбора", формат обязан ей соответствовать — раньше
# DECISION_SCENARIOS рендерился как "scenario"-список, заголовок и содержимое
# расходились). DECISION_WHEN_NOT остаётся "scenario" — это отдельная секция
# "когда не стоит брать", не претендующая на табличную форму по своему заголовку.
_STRUCTURAL_ROLE_FORMAT: dict["B.SkeletonSectionRole", str] = {
    B.SkeletonSectionRole.PRODUCT_COMPARISON: "comparison_table",
    B.SkeletonSectionRole.PROS_CONS: "comparison_table",
    B.SkeletonSectionRole.SUPPORT_CONTACTS: "options_list",
    B.SkeletonSectionRole.DECISION_WHEN_NOT: "scenario",
    B.SkeletonSectionRole.DECISION_SCENARIOS: "comparison_table",
    B.SkeletonSectionRole.FAILURE_DIAGNOSIS: "diagnostic_table",
}

# Формат пассажа -> тип таблицы (2.4: market/comparison/decision/diagnostic).
# Добавлено 2026-09-30 вместе с MARKET_TABLE (по прямому запросу оператора,
# "разные типы таблиц на странице, не одна форма") — раньше draft_tables_to_
# table_blocks() ВСЕГДА получал дефолт table_type=MARKET независимо от
# реальной формы (даже для comparison_table-пассажей), теперь тип таблицы
# соответствует тому, что писателю реально велели построить.
_FORMAT_TABLE_TYPE: dict[str, "C.TableType"] = {
    "comparison_table": C.TableType.COMPARISON,
    "market_table": C.TableType.MARKET,
    "diagnostic_table": C.TableType.DIAGNOSTIC,
}


def _table_type_for_format(fmt: str | None) -> "C.TableType":
    return _FORMAT_TABLE_TYPE.get(fmt or "", C.TableType.MARKET)

# Правило 5.1j (rules/block_b_rules.md) — ключевые слова для отбора из общего
# пула key_facts тех, что реально описывают причины отказа в начислении
# (244-ФЗ/115-ФЗ идентификация, депозит не с карты держателя, самозапрет ЕРАИ,
# арбитраж Legalbet). Простой keyword-match, не отдельная категоризация в
# fact_library — эти факты уже приходят как niche_generic строки a5_pfs
# (_format_key_fact), категория из fact_library (DISPUTE_RESOLUTION/LICENSE/
# REGULATION) здесь не видна напрямую, только текст "parameter: value".
_FAILURE_DIAGNOSIS_KEYWORDS: tuple[str, ...] = (
    "идентификац", "верификац", "самозапрет", "арбитраж", "115-фз", "244-фз",
    "держателя", "заморожен", "отказ",
)


def _diagnostic_facts_for_failure_section(key_facts: list[str], *, limit: int = 5) -> list[str]:
    return [f for f in key_facts if any(kw in f.lower() for kw in _FAILURE_DIAGNOSIS_KEYWORDS)][:limit]

# Аудит пассажей (hook/naturalness/antifake) идёт ОДНИМ batch-вызовом на группу,
# а не вызовом на пассаж: см. passage_auditor_agent._BATCH_SIZE. Значение по
# умолчанию для пассажа, которого почему-то нет в ответе аудитора (совпадает со
# старым StubPassageAuditorClient.default_result).
_DEFAULT_AUDIT = passage_auditor_agent_mod.SemanticAuditResult(hook_present=False, naturalness_ok=True)


def _run_batch_audit(
    auditor: "passage_auditor_agent_mod.PassageAuditorClient",
    targets: list[tuple[str, str]],
    rules: str,
) -> list["passage_auditor_agent_mod.SemanticAuditResult"]:
    """targets = [(label, passage_text)]; возвращает результаты в том же порядке.

    Использует auditor.audit_passages (batch), если он есть и вернул ровно столько
    же результатов, сколько подано; иначе — по одному вызову на пассаж (совместимо
    с любым клиентом, реализующим только audit_passage)."""
    if not targets:
        return []
    texts = [t for _, t in targets]
    batch_fn = getattr(auditor, "audit_passages", None)
    if batch_fn is not None:
        results = list(batch_fn(passages=texts, rules=rules))
        if len(results) == len(texts):
            return results
    return [auditor.audit_passage(passage_text=t, rules=rules) for t in texts]


# ---------------------------------------------------------------------------
# Извлечение данных из FlexibleSection-секций block_a.json
# ---------------------------------------------------------------------------


def _axes_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    if not block_a.a1_gsc_axes.available or not isinstance(block_a.a1_gsc_axes.data, dict):
        return []
    axes = block_a.a1_gsc_axes.data.get("axes")
    return axes if isinstance(axes, list) else []


def _core_vertex_words(block_a: "A.BlockAArtifact") -> list[str]:
    if block_a.a1_gsc_axes.available and isinstance(block_a.a1_gsc_axes.data, dict):
        core = block_a.a1_gsc_axes.data.get("core_vertex_query")
        if isinstance(core, str) and core.strip():
            return core.split()
    return block_a.niche_config.target.target_query.split()


def _thematic_catalog_from_block_a(block_a: "A.BlockAArtifact") -> set[str]:
    if not block_a.a2_catalog.available or not isinstance(block_a.a2_catalog.data, dict):
        return set()
    clusters = block_a.a2_catalog.data.get("clusters", [])
    words: set[str] = set()
    for cluster in clusters:
        if not isinstance(cluster, dict):
            continue
        for w in cluster.get("main_words", []) or []:
            if isinstance(w, str):
                words.add(w.lower())
    return words


def _competitor_codes_from_block_a(block_a: "A.BlockAArtifact") -> list[str]:
    """Кластеры A.2 с frequency_tier='НЕ упоминать' — чужие промокоды (правило 1.4b)."""
    if not block_a.a2_catalog.available or not isinstance(block_a.a2_catalog.data, dict):
        return []
    clusters = block_a.a2_catalog.data.get("clusters", [])
    codes: list[str] = []
    for cluster in clusters:
        if isinstance(cluster, dict) and cluster.get("frequency_tier") == "НЕ упоминать":
            codes.extend(w for w in cluster.get("main_words", []) or [] if isinstance(w, str))
    return codes


# 2026-09-27 (реальный прогон legalbet_freebet_bez_depozita, повторяется с самого
# начала сессии): факт "Tennisi прекратила приём ставок" назначается ОДНОМУ
# заголовку через must_use_facts, но остальные разделы строят свои таблицы/списки
# независимо (изоляция пассажей) и включают Tennisi как живой вариант — реальная
# фактическая нестыковка, не опечатка. Код-детектор + do_not_say для всех
# заголовков, КРОМЕ того, кому этот факт назначен явно.
_DISCONTINUED_STATUS_MARKERS = ("прекратил", "приостановил", "отозван", "лишен лиценз", "лишён лиценз", "закрыт")


def _discontinued_entities_from_block_a(block_a: "A.BlockAArtifact") -> dict[str, str]:
    """entity -> полный текст факта ('Entity: value'), для строк a5_pfs, где value
    описывает прекращение работы/приёма ставок этим брендом."""
    if not block_a.a5_pfs.available or not isinstance(block_a.a5_pfs.data, dict):
        return {}
    result: dict[str, str] = {}
    for r in block_a.a5_pfs.data.get("rows", []) or []:
        if not isinstance(r, dict) or "parameter" not in r or "value" not in r:
            continue
        param = str(r["parameter"])
        value = str(r["value"]).lower()
        if " — " not in param or not any(m in value for m in _DISCONTINUED_STATUS_MARKERS):
            continue
        entity = param.split(" — ", 1)[0].strip()
        if entity:
            result[entity] = f"{r['parameter']}: {r['value']}"
    return result


def _brands_from_block_a(block_a: "A.BlockAArtifact") -> tuple[list[str], list[str]]:
    """Возвращает (все_бренды, чужие_бренды) — первый = свой (main_entity)."""
    main_brand = block_a.niche_config.entity_frame.main_entity
    competitor_brands: list[str] = []
    if block_a.a6_csm.available and isinstance(block_a.a6_csm.data, dict):
        for c in block_a.a6_csm.data.get("competitors", []) or []:
            if isinstance(c, dict) and c.get("competitor_name"):
                competitor_brands.append(c["competitor_name"])
    return [main_brand, *competitor_brands], competitor_brands


def _competitor_body_texts_from_block_a(block_a: "A.BlockAArtifact") -> list[str]:
    """body_text всех сохранённых/собранных страниц конкурентов (A.6 CSM) — сырьё для
    consensus-фильтра филлер-фактов в _facts_for/_pick_unassigned ниже (2026-09-21)."""
    if not block_a.a6_csm.available or not isinstance(block_a.a6_csm.data, dict):
        return []
    return [
        c["body_text"] for c in (block_a.a6_csm.data.get("competitors") or [])
        if isinstance(c, dict) and c.get("body_text")
    ]


def _format_key_fact(row: dict) -> str:
    """PfsRow.scope=niche_generic (2026-09-28) — общая норма ниши, не проверена для
    конкретной сущности страницы (см. схема PfsRowScope) — размечаем текстом прямо
    в строке key_facts, а не тихо: writer не смотрит на поле scope напрямую, но
    видит эту фразу и не должен приписывать факт бренду как подтверждённый."""
    line = f"{row['parameter']}: {row['value']}"
    if row.get("scope") == "niche_generic":
        return f"[общее по нише, не подтверждено для бренда] {line}"
    return line


def _key_facts_from_block_a(block_a: "A.BlockAArtifact", limit: int = 60) -> list[str]:
    """
    limit был 20 (2026-09-25, найдено на прогоне legalbet_freebet_bez_depozita):
    для hub-страниц a5_pfs легко доходит до 200+ строк (fact_library мержит
    факты по ВСЕМ брендам ниши, не одному), но первые ~20 почти всегда общие
    юридические факты (банковская гарантия, 18+, эскалация жалобы), которые
    смержены в a5_pfs раньше per-brand специфики. С limit=20 писатель и
    _pick_unassigned (см. build_block_c_artifact ниже — уже есть анти-повтор
    least-used-first + подтверждение консенсусом конкурентов) физически не
    видели специфичные факты по конкретным букмекерам (условия БЕТСИТИ,
    наличие фрибетов у Fonbet и т.п.) — тот же небольшой набор общих фактов
    крутился по всем ~19 секциям страницы, что и дало реальную находку
    редактора: одни и те же тезисы (гарантия/18+/СРО) повторяются в 3-7
    разделах. Механизм анти-повтора не сломан — ему просто не хватало пула.
    60, не весь список: outline_builder кладёт key_facts ЦЕЛИКОМ в один
    промпт (agents/block_b/outline_builder_agent.py) — не раздувать бесконтрольно.
    """
    if not block_a.a5_pfs.available or not isinstance(block_a.a5_pfs.data, dict):
        return []
    rows = block_a.a5_pfs.data.get("rows", []) or []
    valid_rows = [r for r in rows if isinstance(r, dict) and "parameter" in r and "value" in r]
    ranked = _rank_facts_by_product_relevance(valid_rows, block_a.niche_config)
    return [_format_key_fact(r) for r in ranked[:limit]]


# 2026-09-26 (прямой запрос оператора, реальный прогон legalbet_freebet_bez_depozita):
# a5_pfs на hub-страницах на 80%+ состоит из общих ПО-БРЕНДУ фактов (год основания,
# кэшаут, видеотрансляции, размер приложения) — они не про продукт страницы (фрибет
# без депозита) вообще, просто "всё, что мы знаем про оператора". rows[:limit] брал
# их позиционно, независимо от темы — outline_builder получал пул, где нерелевантных
# фактов физически больше, чем релевантных, и честно раздавал что было (реальная
# находка: "Сравнение фрибетов по условиям" получила в must_use_facts год основания
# и размер Android-приложения ВСЕХ 14 брендов — ни один из этих параметров не про
# фрибет). Не меняем ЧТО в пуле — только порядок: релевантные продукту факты идут
# первыми (stable sort сохраняет исходный порядок внутри каждой группы), poэтому при
# обрезке до limit они не проигрывают более многочисленным общим фактам.
_PIVOT_RELEVANCE_KEYWORDS: dict["A.ProductPivot", tuple[str, ...]] = {
    A.ProductPivot.PROMOKOD: ("промокод",),
    A.ProductPivot.BONUS: ("бонус", "акци"),
    A.ProductPivot.FREEBET: ("фрибет", "бесплатн"),
    A.ProductPivot.TARIFF: ("тариф",),
    A.ProductPivot.POLIS: ("полис", "страхов"),
}


def _product_relevance_keywords(niche_config: "A.NicheConfig") -> tuple[str, ...]:
    keywords = list(_PIVOT_RELEVANCE_KEYWORDS.get(niche_config.niche.product_pivot, ()))
    for word in re.findall(r"[а-яё]{5,}", niche_config.entity_frame.main_entity.lower()):
        keywords.append(word[:6])
    return tuple(dict.fromkeys(keywords))


def _rank_facts_by_product_relevance(rows: list[dict], niche_config: "A.NicheConfig") -> list[dict]:
    keywords = _product_relevance_keywords(niche_config)
    if not keywords:
        return rows

    def _is_relevant(r: dict) -> bool:
        text = f"{r['parameter']} {r['value']}".lower()
        return any(kw in text for kw in keywords)

    return sorted(rows, key=lambda r: not _is_relevant(r))


def _osl_facts_from_block_a(
    block_a: "A.BlockAArtifact", official_source_domain: str | None, limit: int = 60,
) -> set[str]:
    """
    Факты с source_url на official_source_domain (наш собственный официальный
    источник для этого проекта, напр. legalbet.ru — CLI-флаг --official-source-
    domain) — тем же "parameter: value" форматом, что _key_facts_from_block_a,
    чтобы напрямую сравнивать со строками key_facts/_unassigned_facts.

    2026-09-25, найдено на прогоне legalbet_freebet_bez_depozita, по прямому
    запросу оператора ("смягчить фильтр аккуратно"): _pick_unassigned ниже
    требует подтверждения консенсусом >=2 конкурентов (2026-09-21 anti-
    hallucination защита) — но это требование буквального ТЕКСТОВОГО совпадения
    значения факта у >=2 конкурентов. Длинные специфичные факты (полные условия
    бонуса, точный номинал) почти никогда не совпадают дословно между разными
    сайтами (каждый формулирует по-своему) — на реальном прогоне фильтр
    пропускал только 8 из 60 фактов, почти все — короткие значения (числа/
    да-нет/промокоды), которые оставались главными кандидатами и повторялись
    почти в каждом разделе. Наш собственный официальный источник не требует
    независимого подтверждения конкурентами так же, как оно не нужно own-фактам
    от outline_builder (_facts_for передаёт их без фильтра).

    ПОЧЕМУ НЕ PfsRow.confidence: confidence=1.0 у pfs_builder.py/generator_feed.py
    маркирует OSL по ВНУТРЕННЕЙ классификации fact_library (across projects), не
    по official_source_domain ЭТОГО прогона — на реальных данных даже факт из
    буквальной цитаты закона получил confidence=0.9 (verification=SERP-1-2 в
    fact_library, не OSL), а source_url у 44 из 60 строк реально был на
    legalbet.ru. source_url — прямой, а не проксированный сигнал "наш ли это
    источник для ЭТОГО прогона". Не затрагивает саму защиту — SERP-3+/SERP-1-2
    факты БЕЗ source_url на official_source_domain по-прежнему требуют консенсуса.
    """
    if not official_source_domain:
        return set()
    if not block_a.a5_pfs.available or not isinstance(block_a.a5_pfs.data, dict):
        return set()
    rows = block_a.a5_pfs.data.get("rows", []) or []
    domain = official_source_domain.lower()
    return {
        f"{r['parameter']}: {r['value']}"
        for r in rows[:limit]
        if isinstance(r, dict) and "parameter" in r and "value" in r
        and domain in str(r.get("source_url", "")).lower()
    }


def _planned_triplet_hints_from_block_a(block_a: "A.BlockAArtifact", limit: int = 20) -> list[str]:
    """
    Триплет-кандидаты для писателя пассажа, ДО того, как он написал хоть слово —
    не путать с agents/block_d/triplet_generator_agent.py, который извлекает
    триплеты ПОСЛЕ (из уже готового текста, provenance_text_span — буквальная
    цитата пассажа). До 2026-09-24 Block C вообще не видел a9_predicate_map —
    писатель формулировал текст вслепую, а Block D потом набирал триплеты из
    того, что случайно получилось. Легалбетовский протокол делает наоборот: поле
    {triplets} в ТЗ заполняется ДО текста (Шаг 6) и передаётся писателю как
    материал (Шаг 7).

    Правило прикладного применения: это подсказки, не обязательный список для
    исполнения — a9_predicate_map общий на всю страницу (топ-7 вершин), не
    разбит по H2 (та же страничная, не построчная, гранулярность, что уже у
    vertex_hints/key_facts в этом файле), поэтому писатель сам фильтрует, что
    относится к его заголовку. Block D после этого продолжает работать как
    раньше, тем же дешёвым извлекающим вызовом — этот список только повышает
    шанс, что там реально будет что извлекать (меньше unverified_triplets на
    гейте D->E, см. orchestrator/gates.py::gate_d_to_e).

    Важно: top_predicates/top_objects — НЕЗАВИСИМО ранжированные частотные списки
    из текста конкурентов (predicate_extractor.py), не готовые проверенные пары.
    Зипать их поэлементно значило бы выдавать за факт случайное совпадение
    индексов — вместо этого предикаты и объекты перечисляются раздельно, как
    материал для построения SVO-конструкции (сущность подлежащим — правило 2.2,
    02-mozg Блок A), а не как «сущность — связь — объект»-триплет, которому
    писатель может поверить как факту. Конкретное число/значение по-прежнему
    берётся ТОЛЬКО из key_facts/attribute_lines — эта функция даёт только
    структуру предложения, не содержание.
    """
    if not block_a.a9_predicate_map.available or not isinstance(block_a.a9_predicate_map.data, dict):
        return []
    entries = block_a.a9_predicate_map.data.get("entries") or []
    hints: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("vertex"):
            continue
        vertex = entry["vertex"]
        predicates = [p.get("predicate") for p in (entry.get("top_predicates") or []) if isinstance(p, dict) and p.get("predicate")]
        objects = [o for o in (entry.get("top_objects") or []) if isinstance(o, str)]
        if not predicates and not objects:
            continue
        parts = []
        if predicates:
            parts.append(f"частые связи у конкурентов: {', '.join(predicates[:3])}")
        if objects:
            parts.append(f"частые объекты: {', '.join(objects[:3])}")
        hints.append(f"{vertex} — " + "; ".join(parts))
    return hints[:limit]


def _plan_real_triplets_by_heading(
    *,
    block_a: "A.BlockAArtifact",
    content_rows: list["B.SkeletonRow"],
    main_entity: str,
    triplet_generator: "triplet_generator_agent_mod.TripletGeneratorClient | None",
) -> dict[str, list[str]]:
    """
    2026-09-25, прямой запрос оператора после разбора legalbet-text-1-0.zip:
    _planned_triplet_hints_from_block_a выше (1.9 плана внедрения legalbet-skill)
    даёт писателю только раздельные частотные списки предикатов/объектов
    конкурентов — сознательный компромисс, зафиксированный в плане, чтобы не
    трогать тиринг моделей Block D (см. docstring triplet_generator_agent.py).
    Но это не настоящие триплеты: legalbet-протокол (`{triplets}` в ТЗ Шаг 6)
    формирует их ДО текста той же методологией, что использует финальное
    извлечение, и передаёт как материал.

    Эта функция закрывает разрыв: та же LLM/схема, что Block D (тот же
    triplet_generator_agent, тот же rules/block_d_rules.md, тот же контролируемый
    словарь предикатов), но запущенная ДО написания пассажа — на фрагментах
    конкурентов по оси (passage_context.build_competitor_excerpts), а не на ещё
    не написанном собственном тексте. Block D продолжает работать после Block C
    без изменений — извлекает/валидирует то, что реально попало в финальный
    текст; эта функция не заменяет его, а даёт писателю реальный материал
    заранее (вместо слепого сочинения + постфактум-извлечения).

    Optional (None по умолчанию — обратная совместимость со старыми вызовами и
    тестами, которые не передают triplet_generator вообще). Не best-effort:
    падение реального вызова здесь означает то же самое, что падение любого
    другого LLM-вызова этого файла (write_passage и т.п.) — пайплайн должен
    честно упасть, а не тихо откатиться на менее качественный материал.
    """
    if triplet_generator is None:
        return {}
    items: list[dict] = []
    headings_order: list[str] = []
    for row in content_rows:
        excerpts = passage_context_mod.build_competitor_excerpts(
            block_a, gsc_axis_ref=row.gsc_axis_ref, heading=row.heading,
        )
        excerpt_text = "\n\n".join(text for _name, text in excerpts if text)
        if not excerpt_text.strip():
            continue
        items.append({"heading": row.heading, "passage_text": excerpt_text})
        headings_order.append(row.heading)
    if not items:
        return {}
    rules_d = triplet_generator_agent_mod.load_rules_slice()
    if hasattr(triplet_generator, "generate_triplets_batch"):
        batches = triplet_generator.generate_triplets_batch(items=items, main_entity=main_entity, rules=rules_d)
    else:
        batches = [
            triplet_generator.generate_triplets(
                heading=it["heading"], passage_text=it["passage_text"], main_entity=main_entity, rules=rules_d,
            )
            for it in items
        ]
    return {
        heading: [f"{t.subject} — {t.predicate} — {t.object}" for t in batch.triplets]
        for heading, batch in zip(headings_order, batches)
    }


def _opposition_candidates_from_block_a(
    block_a: "A.BlockAArtifact", competitor_bodies: list[str]
) -> list[str]:
    """
    П13 (SPEC-перестройка legalbet-text, 2.3 плана внедрения legalbet-skill):
    находит числа в телах конкурентов, расходящиеся с каноном fact_library —
    готовый материал для явного опровержения ("Х указывает Y ₽, но фактически
    Z ₽"), а не просто пропущенный ложный факт. Использует ту же реentity-
    резолюцию, что auto-обогащение Block A (agents/block_a/pipeline.py::
    _resolve_fact_library_entity) — единая точка правды, не второй способ
    угадать бренд по main_entity.
    """
    if not competitor_bodies:
        return []
    vertical = block_a_pipeline_mod._fact_library_vertical_slug(block_a.niche_config.niche.vertical)
    entity = block_a_pipeline_mod._resolve_fact_library_entity(vertical, block_a.niche_config)
    facts = list(fl_store_mod.load_facts(vertical, entity)) if entity else []
    facts += fl_store_mod.load_facts(vertical, None)
    if not facts:
        return []
    candidates = opposition_candidates_mod.find_opposition_candidates(competitor_bodies, facts)
    return [
        f"Конкурент указывает {c.predicate_label} = {c.competitor_value}, "
        f"по нашим проверенным данным {c.canonical_value} — материал для явного опровержения"
        for c in candidates
    ]


def _attribute_rows_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    """A.12 Attribute Map (правило 3.12), если собрана — структурированные атрибуты
    для писателя пассажа вместо плоских key_facts (тот же аксессор, что в
    agents/block_e/aggregator.py)."""
    if not block_a.a12_attribute_map.available or not isinstance(block_a.a12_attribute_map.data, dict):
        return []
    return [r for r in (block_a.a12_attribute_map.data.get("rows") or []) if isinstance(r, dict)]


def _vertex_hints_from_block_a(block_a: "A.BlockAArtifact", limit: int = 15) -> list[str]:
    if not block_a.a7_vertices.available or not isinstance(block_a.a7_vertices.data, dict):
        return []
    vertices = block_a.a7_vertices.data.get("vertices", []) or []
    return [v["vertex"] for v in vertices[:limit] if isinstance(v, dict) and "vertex" in v]


def _citation_rows_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    if not block_a.a3_citation_groups.available or not isinstance(block_a.a3_citation_groups.data, dict):
        return []
    data = block_a.a3_citation_groups.data
    rows = (data.get("top_bigrams") or []) + (data.get("top_trigrams") or [])
    return [r for r in rows if isinstance(r, dict) and "phrase" in r]


def _faq_questions_from_block_a(block_a: "A.BlockAArtifact", limit: int = 8) -> list[str]:
    """
    Правило 1.4j: FAQ строится из A.13 Question Map (GSC-вопросы + вопросы-
    заголовки конкурентов), отсортированного по impr — top_questions_by_impr.
    A.4 PAA-карта (если когда-нибудь появится реальный источник PAA) имеет
    приоритет, т.к. PAA — это буквально то, что показывает Google под выдачей,
    более прямой сигнал спроса, чем восстановленный по GSC/заголовкам вопрос.
    Дедуп по нормализованному тексту — тот же принцип, что question_map_builder.
    """
    seen_norm: set[str] = set()
    result: list[str] = []

    if block_a.a4_paa_map.available and isinstance(block_a.a4_paa_map.data, dict):
        for q in block_a.a4_paa_map.data.get("questions", []) or []:
            if isinstance(q, dict) and q.get("question"):
                text = q["question"]
                key = text.strip().rstrip("?").lower()
                if key not in seen_norm:
                    seen_norm.add(key)
                    result.append(text)

    if len(result) < limit and block_a.a13_question_map.available and isinstance(block_a.a13_question_map.data, dict):
        raw_questions = block_a.a13_question_map.data.get("questions", []) or []
        raw_questions = sorted(raw_questions, key=lambda q: q.get("impr_gsc", 0) if isinstance(q, dict) else 0, reverse=True)
        for q in raw_questions:
            if len(result) >= limit:
                break
            if not isinstance(q, dict) or not q.get("question_normalized"):
                continue
            text = q["question_normalized"]
            key = text.strip().rstrip("?").lower()
            if key not in seen_norm:
                seen_norm.add(key)
                result.append(text)

    return result[:limit]


def _pick_axis_word(axis: dict | None, vertex_words: list[str]) -> str | None:
    if not axis:
        return None
    keywords = axis.get("axis_keywords") or ([axis["axis_name"]] if axis.get("axis_name") else [])
    vertex_lower = {w.lower() for w in vertex_words}
    for w in keywords:
        if isinstance(w, str) and w.lower() not in vertex_lower:
            return w
    return keywords[0] if keywords else None


_SLUG_STRIP_RE = re.compile(r"[^a-zа-яё0-9]+", re.IGNORECASE)

_TOC_MIN_H2 = 10  # правило 9.14 (tocScore): TOC обязателен для Pillar-страниц 10+ H2


def _slugify(heading: str) -> str:
    """id-атрибут якоря: main-ключ читаем в id (HTML5 разрешает Unicode в id), не 'section-N'."""
    slug = _SLUG_STRIP_RE.sub("-", heading.lower()).strip("-")
    return slug or "section"


def _build_toc(content_rows: list["B.SkeletonRow"], page_type) -> list["C.TocEntry"]:
    if page_type != A.PageType.PILLAR or len(content_rows) < _TOC_MIN_H2:
        return []
    seen: dict[str, int] = {}
    entries = []
    for row in content_rows:
        base_slug = _slugify(row.heading)
        n = seen.get(base_slug, 0)
        seen[base_slug] = n + 1
        anchor_id = base_slug if n == 0 else f"{base_slug}-{n}"
        entries.append(C.TocEntry(heading=row.heading, anchor_id=anchor_id))
    return entries


# ---------------------------------------------------------------------------
# Сборка артефакта
# ---------------------------------------------------------------------------


def build_block_c_artifact(
    *,
    page_slug: str,
    block_a: "A.BlockAArtifact",
    block_b: "B.BlockBArtifact",
    lead_writer: "lead_writer_agent_mod.LeadWriterClient",
    passage_writer: "passage_writer_agent_mod.PassageWriterClient",
    passage_auditor: "passage_auditor_agent_mod.PassageAuditorClient",
    revision: int = 1,
    extra_key_facts: list[str] | None = None,
    editor: "editor_agent_mod.EditorClient | None" = None,
    coverage_analyst: "competitor_coverage_agent_mod.CompetitorCoverageClient | None" = None,
    triplet_generator: "triplet_generator_agent_mod.TripletGeneratorClient | None" = None,
    official_source_domain: str | None = None,
    previous_artifact: "C.BlockCArtifact | None" = None,
    retry_scope: list[str] | None = None,
) -> tuple["C.BlockCArtifact", list[str]]:
    # extra_key_facts — атомарные факты из fact_library (generator_feed.atomic_facts),
    # форма "ярлык: значение", НЕ готовые предложения. Добавляются в общий пул key_facts
    # наравне с a5_pfs. Пусто по умолчанию — обратная совместимость.
    #
    # previous_artifact/retry_scope (2026-09-21, по прямому запросу оператора —
    # "полная пересборка Block C ради 1-2 незакрытых цитатных фраз — слишком
    # дорого, нужна точечная правка, второй промпт не должен выглядеть как
    # первый"): передаются ТОЛЬКО при настоящем ретрае E->C (см.
    # orchestrator/state_machine.py._run_block, orchestrator/gates.py.gate_e_to_publish).
    # retry_scope — список "heading :: phrase" (CITATION_RETRY_SCOPE_SEP,
    # schemas/common.py), не просто список заголовков, как у Block D: Block C
    # должен знать НЕ ТОЛЬКО какой пассаж трогать, но и ЧТО именно в нём
    # исправить, иначе повторный вызов писателя был бы слепым ре-роллом.
    # Content-пассажи ВНЕ retry_scope переиспользуются из previous_artifact без
    # LLM-вызова (write_passage не зовётся вообще); пассажи В retry_scope идут
    # на passage_writer.revise_passage() — ПРАВКУ уже готового текста под
    # названную причину, не write_passage() с нуля (см. докстринг
    # build_passage_revision_user_content). Если previous_artifact передан, а
    # retry_scope пуст/None, или клиент не умеет revise_passage (см. hasattr
    # ниже) — падаем обратно на полную пересборку, как раньше (обратная
    # совместимость со старыми клиентами/тестами).
    # style_issues_by_heading — тот же "heading :: payload" формат, но payload
    # начинается с NATURALNESS_RETRY_TAG ("[2.15] ..."): gate_c_to_d кодирует так
    # нарушения правила 2.15 (императивы), отличая их от missing_phrases_by_heading
    # (см. schemas.common.NATURALNESS_RETRY_TAG). Одна запись — одно замечание
    # audit'а, тег снят перед тем как отдать текст в build_passage_style_revision_user_content.
    missing_phrases_by_heading: dict[str, list[str]] = {}
    style_issues_by_heading: dict[str, list[str]] = {}
    fact_issues_by_heading: dict[str, list[str]] = {}
    for entry in retry_scope or []:
        heading, sep, phrase = entry.partition(CITATION_RETRY_SCOPE_SEP)
        if not sep:
            continue
        if phrase.startswith(NATURALNESS_RETRY_TAG):
            style_issues_by_heading.setdefault(heading, []).append(phrase[len(NATURALNESS_RETRY_TAG):])
        elif phrase.startswith(UNVERIFIED_FACT_RETRY_TAG):
            fact_issues_by_heading.setdefault(heading, []).append(phrase[len(UNVERIFIED_FACT_RETRY_TAG):])
        else:
            missing_phrases_by_heading.setdefault(heading, []).append(phrase)
    prev_passage_by_heading: dict[str, "C.Passage"] = (
        {p.h2_ref: p for p in previous_artifact.passages} if previous_artifact is not None else {}
    )
    prev_tables_by_heading: dict[str, list["C.TableBlock"]] = {}
    if previous_artifact is not None:
        for t in previous_artifact.tables:
            if t.heading:
                prev_tables_by_heading.setdefault(t.heading, []).append(t)

    rules_lead = lead_writer_agent_mod.load_rules_slice()
    rules_passage = passage_writer_agent_mod.load_rules_slice()
    rules_audit = passage_auditor_agent_mod.load_rules_slice()

    main_entity = block_a.niche_config.entity_frame.main_entity
    target_query = block_a.niche_config.target.target_query
    query_words = target_query.split()

    axes = _axes_from_block_a(block_a)
    axes_by_name = {a["axis_name"]: a for a in axes if isinstance(a, dict) and "axis_name" in a}
    vertex_words = _core_vertex_words(block_a)
    thematic_catalog = _thematic_catalog_from_block_a(block_a)
    competitor_codes = _competitor_codes_from_block_a(block_a)
    all_brands, competitor_brands = _brands_from_block_a(block_a)
    key_facts = _key_facts_from_block_a(block_a)
    osl_facts = _osl_facts_from_block_a(block_a, official_source_domain)
    for f in extra_key_facts or []:
        if f not in key_facts:
            key_facts.append(f)
    vertex_hints = _vertex_hints_from_block_a(block_a)
    triplet_hints = _planned_triplet_hints_from_block_a(block_a)
    attribute_rows = _attribute_rows_from_block_a(block_a)  # A.12 (3.12), пусто если не собрана
    competitor_bodies_for_facts = _competitor_body_texts_from_block_a(block_a)
    opposition_hints = _opposition_candidates_from_block_a(block_a, competitor_bodies_for_facts)
    homonym_hints = homonym_check_mod.load_homonym_table(
        block_a_pipeline_mod._fact_library_vertical_slug(block_a.niche_config.niche.vertical)
    )
    # 2026-09-26: см. докстринг brand_spelling_block в passage_writer_agent.py —
    # без этого каждый изолированный пассаж сам выбирает алфавит для бренда.
    brand_spelling = fl_store_mod.load_brand_names(
        block_a_pipeline_mod._fact_library_vertical_slug(block_a.niche_config.niche.vertical)
    )
    discontinued_entities = _discontinued_entities_from_block_a(block_a)

    def _discontinued_do_not_say(own_facts: list[str] | None) -> list[str]:
        own_text = " ".join(own_facts or [])
        return [name for name, fact in discontinued_entities.items() if fact not in own_text]

    def _drop_non_status_discontinued_facts(facts: list[str] | None) -> list[str] | None:
        # 2026-09-27: outline_builder не знает про "прекратил работу" статус и
        # спокойно назначает ДРУГИЕ факты про ту же сущность (депозит, срок
        # вывода) как must_use_facts другому заголовку — тогда key_facts прямо
        # требует "включи Tennisi: 10-300 ₽", а do_not_say выше просит не
        # упоминать Tennisi вовсе: конфликт, и key_facts (явное требование)
        # выигрывает у do_not_say (общий запрет) на практике. Фильтруем СНАЧАЛА,
        # до конфликта: любой факт про прекратившую работу сущность выбрасываем
        # из must_use_facts, кроме самого факта о прекращении.
        if not facts:
            return facts
        kept = []
        for f in facts:
            entity = f.split(" — ", 1)[0].strip() if " — " in f else None
            if entity in discontinued_entities and f != discontinued_entities[entity]:
                continue
            kept.append(f)
        return kept

    semantic_warnings: list[str] = []

    # (label, passage_text) для всех пассажей, требующих семантического аудита.
    # Собирается по ходу генерации, а аудит идёт ОДНИМ batch-проходом ниже —
    # вместо вызова passage_auditor на каждый из ~19 пассажей страницы.
    audit_targets: list[tuple[str, str]] = []

    def _record_audit(label: str, result: "passage_auditor_agent_mod.SemanticAuditResult") -> None:
        if not result.naturalness_ok:
            semantic_warnings.append(f"{label}: naturalness issues: {result.naturalness_issues}")
        if result.contains_antifake_marker and result.antifake_construction == "invalid":
            semantic_warnings.append(f"{label}: antifake marker invalid: {result.antifake_violation_reason}")

    # --- Lead + Title/H1/Meta (Шаг 8, формула 2.1 / 4.1e / 4.1b) ---
    main_axis = max(axes, key=lambda a: a.get("impr_pct", 0), default=None)
    lead_draft = lead_writer.write_lead(
        main_entity=main_entity,
        target_query=target_query,
        main_axis_name=main_axis.get("axis_name") if main_axis else None,
        main_axis_keywords=main_axis.get("axis_keywords", []) if main_axis else [],
        key_facts=key_facts,
        brands=all_brands,
        rules=rules_lead,
    )
    title = counters_mod.fit_title_length(lead_draft.title_draft)
    meta_description = counters_mod.fit_meta_description_length(lead_draft.meta_description_draft)
    h1 = lead_draft.h1_draft

    main_axis_word = _pick_axis_word(main_axis, vertex_words)
    main_anchor = (
        counters_mod.find_bm25tp_anchor(
            lead_draft.text, main_axis["axis_name"], vertex_words, main_axis_word, thematic_catalog
        )
        if main_axis and main_axis_word
        else None
    )
    lead = C.LeadPassage(
        text=lead_draft.text,
        contains_main_gsc_axis_anchor=main_anchor is not None,
        numbers_count=lead_draft.numbers_count,
        brands_count=lead_draft.brands_count,
    )
    audit_targets.append(("lead", lead_draft.text))

    # --- Content-пассажи (Шаги 9-11, один вызов passage_writer на H2/H3) ---
    content_rows = [r for r in block_b.skeleton if r.role == B.SkeletonSectionRole.CONTENT]
    ranked_by_impr = sorted(content_rows, key=lambda r: r.impr_pct or 0, reverse=True)
    top3_headings = {r.heading for r in ranked_by_impr[:3]}

    real_triplet_hints_by_heading = _plan_real_triplets_by_heading(
        block_a=block_a, content_rows=content_rows, main_entity=main_entity,
        triplet_generator=triplet_generator,
    )

    # citation_rows считается здесь (не только ниже у audit-секции, где он был
    # раньше) — нужен ДО генерации пассажей для _distribute_citation_phrases, см.
    # докстринг INJECT_CITATION_TARGETS_INTO_PASSAGE_WRITER выше.
    citation_rows = _citation_rows_from_block_a(block_a)
    citation_phrases_by_heading = (
        _distribute_citation_phrases(citation_rows, [r.heading for r in content_rows])
        if INJECT_CITATION_TARGETS_INTO_PASSAGE_WRITER
        else {}
    )

    # Разбор покрытия темы конкурентами (competitor_coverage_agent, ОДИН LLM-вызов
    # на страницу) — если клиент передан и есть корпус конкурентов. Результат по
    # каждому H2: паттерн (формат/тон/факты/пробелы) для писателя пассажа + поле
    # format перебивает эвристику passage_context.decide_passage_format. Нет
    # клиента / нет конкурентов -> {} и passage_context падает на строковый срез.
    coverage_by_heading: dict[str, dict] = {}
    _competitors_for_coverage = (
        block_a.a6_csm.data.get("competitors") or []
        if block_a.a6_csm.available and isinstance(block_a.a6_csm.data, dict)
        else []
    )
    if coverage_analyst is not None and content_rows and _competitors_for_coverage:
        _coverage_outline = [
            {
                "heading": r.heading,
                "gsc_axis_ref": r.gsc_axis_ref,
                "formula": r.formula.value if r.formula else None,
            }
            for r in content_rows
        ]
        _coverage_result = coverage_analyst.analyze_coverage(
            outline=_coverage_outline,
            competitors=_competitors_for_coverage,
            rules=competitor_coverage_agent_mod.load_rules_slice(),
        )
        coverage_by_heading = {it.heading: it.model_dump(mode="json") for it in _coverage_result.items}

    # Карта «остальных разделов страницы» для каждого пассажа: заголовок + бриф.
    # Пассаж пишется изолированно (ТЗ 2.4); без этого списка N писателей тянут из
    # общего пула key_facts одни и те же тезисы в разные абзацы.
    page_section_briefs: list[tuple[str, str]] = [
        (r.heading, r.content_brief or "") for r in content_rows
    ]
    if block_b.faq_outline:
        page_section_briefs += [
            (f"FAQ: {e.question}", e.content_brief or "") for e in block_b.faq_outline[:8]
        ]
    page_section_briefs += [
        (e.heading, "") for e in block_b.baseline_sections
        if e.section_type != B.BaselineSectionType.FAQ
    ]
    page_section_briefs += [
        (r.heading, "") for r in block_b.skeleton if r.role in _STRUCTURAL_ROLES
    ]

    def _siblings_excluding(label: str) -> list[tuple[str, str]]:
        return [(h, b) for h, b in page_section_briefs if h != label]

    # Раздача фактов. outline_builder (Block B) должен раскладывать must_use_facts
    # дизъюнктно по H2/FAQ; там, где он этого не сделал, раньше в КАЖДЫЙ пассаж
    # уходил весь пул key_facts -> один и тот же факт-тезис в разных абзацах.
    # Теперь: секция со своими must_use_facts получает их + немного глобально
    # нераспределённых; секция без назначения — только нераспределённый остаток
    # (а если must_use_facts не проставлены нигде — весь пул, как раньше).
    # _fact_core — сравнение БЕЗ ведущей "[...]"-пометки (2026-09-29, реальный
    # кейс: outline_builder (Block B) иногда сокращает тег niche_generic-факта
    # в must_use_facts ("[общее по нише] X") относительно того, как его же
    # тегирует _format_key_fact выше в общем пуле key_facts ("[общее по нише,
    # не подтверждено для бренда] X") — тот же факт, разные строки, точное
    # сравнение НЕ видело совпадения, и filler-подбор ниже отдавал писателю
    # один и тот же факт дважды: один раз как "свой" (must_use_facts), второй
    # раз как "общий, не подтверждено для бренда" (filler) — противоречивая
    # разметка одного и того же утверждения в одном промпте.
    def _fact_core(f: str) -> str:
        return re.sub(r"^\[[^\]]*\]\s*", "", f)

    _assigned_facts: set[str] = set()
    for r in content_rows:
        _assigned_facts.update(r.must_use_facts or [])
    for e in (block_b.faq_outline or [])[:8]:
        _assigned_facts.update(e.must_use_facts or [])
    _assigned_fact_cores = {_fact_core(f) for f in _assigned_facts}
    _unassigned_facts = [f for f in key_facts if _fact_core(f) not in _assigned_fact_cores]

    # Реальный прогон показал, что даже эта раздача не спасает от повтора одного
    # тезиса по всей странице (redundancy.py и editor независимо поймали "17 БК +
    # гарантия 500 млн ₽" в 6 разделах): [:3]/весь список брались с ФИКСИРОВАННОГО
    # начала _unassigned_facts на КАЖДЫЙ вызов — любой факт около начала списка
    # (обычно самый заметный/рыночный) утекал почти в каждый пассаж без own-фактов
    # или с недобором. _fact_usage — счётчик "сколько раз факт уже отдан филлером";
    # _pick_unassigned каждый раз берёт наименее использованные (стабильная
    # сортировка сохраняет исходный порядок при равном счётчике) и увеличивает их
    # счётчик — так разные H2 получают разные факты-заполнители вместо одних и тех
    # же самых заметных.
    #
    # 2026-09-21, по прямому запросу оператора (реальный прогон legalbet_vse_promokodi
    # показал ту же "17 БК + гарантия 500 млн" утечку СНОВА через это же место,
    # несмотря на _fact_usage): "категорически нельзя скармливать всю библиотеку
    # фактов" — filler больше не подбирается вслепую из общего пула (был даже
    # "return ... or key_facts" — весь пул целиком как крайний фолбэк). Теперь
    # filler-кандидат допускается, только если независимо подтверждён консенсусом
    # конкурентов: то же самое значение буквально встречается в body_text >=2 ИЗ
    # сохранённых/собранных страниц конкурентов (count_competitor_mentions — тот же
    # примитив, что Block D hallucination_audit использует для Verified_Source
    # SERP-1-2/SERP-3+, отдельно не переизобретаем). Если ни один кандидат не
    # наберёт консенсус — пассаж пишется без филлер-фактов вообще, это ожидаемо
    # и штатно (own-факты от outline_builder никак не затронуты этим фильтром).
    _fact_usage: Counter[str] = Counter()

    def _confirmed_by_competitors(fact: str) -> bool:
        # OSL (наш официальный источник, см. _osl_facts_from_block_a) — исключение
        # из требования независимого подтверждения конкурентами, тот же принцип,
        # что уже даёт own-факты от outline_builder (см. комментарий выше).
        if fact in osl_facts:
            return True
        value = fact.split(": ", 1)[-1]
        return hallucination_audit_mod.count_competitor_mentions(value, competitor_bodies_for_facts) >= 2

    def _pick_unassigned(n: int, exclude: "set[str] | None" = None) -> list[str]:
        exclude_cores = {_fact_core(f) for f in (exclude or set())}
        candidates = sorted(
            (f for f in _unassigned_facts if _fact_core(f) not in exclude_cores and _confirmed_by_competitors(f)),
            key=lambda f: _fact_usage[f],
        )
        picked = candidates[:n]
        _fact_usage.update(picked)
        return picked

    def _facts_for(own: list[str] | None) -> list[str]:
        if own:
            return list(own) + _pick_unassigned(3, exclude=set(own))
        return _pick_unassigned(3)

    # Формат вывода (пункт 2) выбирается до генерации и запоминается — им же
    # помечается C.Passage.passage_format для аудита «формат соблюдён» в Block E.
    passage_format_by_heading: dict[str, str] = {}
    # «Разделы, которые читатель уже прошёл» (пункт 5) — накапливается по ходу
    # генерации content-H2 в порядке скелета.
    _prior_headings: list[str] = []

    # attribute_rows (A.12) — ОДИН общий набор атрибутов на всю страницу (rules/
    # block_a_rules.md: "максимум одна строка на класс, 0-11 строк всего"), но
    # раньше передавался в build_passage_context ЦЕЛИКОМ и БЕЗ фильтра в КАЖДЫЙ
    # пассаж — в отличие от key_facts, у которого уже есть дизъюнктное
    # распределение (must_use_facts/_pick_unassigned/_fact_usage выше). Реальный
    # кейс (страница промокода Балтбет, 2026-09-29): "Размер — 25 000 ₽" попадал
    # в промпт раздела, чей собственный content_brief/constraints прямо запрещали
    # называть сумму здесь ("это отдельный H2") — источник повтора одной и той же
    # цифры почти в каждом разделе страницы, пойманный редактором как избыточность.
    # _attr_usage throttling — тот же принцип, что _fact_usage выше: каждая
    # атрибут-строка (по value — конкретное число/значение, не по классу) один раз
    # уходит первому пассажу, которому она реально понадобилась (порядок —
    # порядок разделов в skeleton, затем FAQ, затем baseline/сравнение/итоги —
    # см. порядок вызовов ниже), дальше не повторяется, полностью убирает повтор
    # одной и той же атрибут-строки по 8-12 разделам, которого не должно быть по
    # духу самого правила A.12 ("одна авторитетная строка на класс").
    #
    # relevance-фильтр (2026-09-29, прямой запрос оператора после разбора этого
    # же промпта: "атрибуты не нужно использовать все в одном пассаже, только
    # при необходимости") — throttling один убирает ПОВТОР, но не чинит то, что
    # ПЕРВЫЙ раздел получал все 0-11 строк разом, включая явно чужие по теме
    # (напр. "Партнёрская сеть/каналы" в разделе, который вообще не про каналы).
    # Строка допускается к разделу, только если имя её класса (A.ATTRIBUTE_CLASS_NAMES)
    # пересекается по словам с heading/content_brief/key_theses ЭТОГО раздела.
    #
    # НЕ passage_context_mod._tokens (точное совпадение слов) — проверено на
    # реальной странице (промокод Балтбет): "Размер / страховая сумма" против
    # заголовка "...суммы и условия по номиналам" не пересекается НИ ОДНИМ словом
    # (сумма/суммы — разные словоформы, точного совпадения нет), а короткие
    # стоп-слова типа "что" ложно совпадают почти с любым заголовком. Здесь —
    # усечение до 5-символьной "квази-основы" (дешёвая замена стемминга для
    # русского) плюс стоп-лист, отдельно от _tokens (тот используется в
    # build_must_answer_questions и build_competitor_excerpts — трогать их
    # поведение этой правкой не нужно).
    _RU_STOPWORDS = frozenset((
        "что", "как", "и", "в", "на", "для", "или", "от", "до", "по", "с", "у", "о", "а", "но",
        "не", "это", "эта", "этот", "эти", "за", "из", "к", "же", "ли", "бы", "при", "под",
        "над", "без", "про", "между", "все", "всё", "его", "она", "они", "того", "своей",
    ))

    def _content_tokens(text: str) -> set[str]:
        words = passage_context_mod._WORD_RE.findall((text or "").lower())
        # усечение до 4 (не 5) символов: "сумма"/"суммы" расходятся уже в 5-м
        # символе (падежное окончание) — 4-символьная квазиоснова "сумм" ловит
        # оба варианта, реальная проверка на странице промокода Балтбет.
        return {w[:4] for w in words if w not in _RU_STOPWORDS and len(w) >= 4}

    _attr_usage: Counter[str] = Counter()
    _ATTR_MAX_USES = 1

    def _attribute_class_tokens(row: dict) -> set[str]:
        # Имя класса ("Покрытие (что входит)") почти никогда не пересекается по
        # словам с реальными заголовками — само ЗНАЧЕНИЕ атрибута ("фрибет",
        # "отыграть ×10", "25 000 ₽") обычно пересекается гораздо надёжнее
        # (заголовок "Какой ФРИБЕТ даёт промокод" буквально содержит слово из
        # значения), поэтому матчим по объединению имени класса И значения.
        try:
            cls = A.AttributeClass(int(row["attribute_class"]))
            cls_name = A.ATTRIBUTE_CLASS_NAMES[cls]
        except (KeyError, ValueError, TypeError):
            cls_name = ""
        return _content_tokens(cls_name) | _content_tokens(str(row.get("value", "")))

    # Страховка от потери покрытия (E.8, Block E требует >=9/11 атрибут-классов
    # буквально в тексте YMYL-страницы): relevance-фильтр ниже показывает строку
    # ТОЛЬКО разделам, чьи heading/brief пересекаются с именем класса — но имя
    # класса ("Размер / страховая сумма") часто не пересекается ни с одним
    # заголовком дословно, даже когда строка топически всем нужна. Если строка
    # не подошла НИ ОДНОМУ разделу страницы (page_section_briefs — полный список
    # heading+brief, включая FAQ/baseline), фильтр для неё отключается — лучше
    # отдать её первому, кто спросит (старое поведение), чем молча потерять
    # покрытие класса на всей странице.
    _attr_relevant_anywhere: dict[str, bool] = {}
    for r in attribute_rows:
        if not isinstance(r, dict):
            continue
        cls_tokens = _attribute_class_tokens(r)
        _attr_relevant_anywhere[str(r.get("value"))] = any(
            cls_tokens & (_content_tokens(h) | _content_tokens(b))
            for h, b in page_section_briefs
        )

    def _attribute_rows_for(heading: str = "", extra_text: str = "", exclude_text: str = "") -> list[dict]:
        section_tokens = _content_tokens(heading) | _content_tokens(extra_text)
        # exclude_text — row.constraints ("НЕ раскрывай здесь — закреплено за
        # другим H2"): content_brief иногда УПОМИНАЕТ тему именно затем, чтобы её
        # исключить ("не описывает конкретные суммы бонусов"), и совпадение по
        # словам тогда ложно выглядит как релевантность. constraints — явный,
        # структурный сигнал "не сюда", ему приоритет над текстовым совпадением.
        exclude_tokens = _content_tokens(exclude_text)
        picked = [
            r for r in attribute_rows
            if isinstance(r, dict)
            and _attr_usage[str(r.get("value"))] < _ATTR_MAX_USES
            and not (_attribute_class_tokens(r) & exclude_tokens)
            and (
                not section_tokens
                or _attribute_class_tokens(r) & section_tokens
                or not _attr_relevant_anywhere.get(str(r.get("value")), False)
            )
        ]
        for r in picked:
            _attr_usage[str(r.get("value"))] += 1
        return picked

    passage_drafts: list[tuple["B.SkeletonRow", str]] = []
    generated_tables: list["C.TableBlock"] = []
    for position_index, row in enumerate(content_rows):
        axis = axes_by_name.get(row.gsc_axis_ref) if row.gsc_axis_ref else None
        axis_keywords = axis.get("axis_keywords", []) if axis else []
        _cov_item = coverage_by_heading.get(row.heading)
        ctx = passage_context_mod.build_passage_context(
            block_a=block_a,
            heading=row.heading,
            axis_keywords=axis_keywords,
            formula=row.formula,
            role="content",
            impr_pct=row.impr_pct,
            is_top3=row.heading in top3_headings,
            position_index=position_index,
            total_sections=len(content_rows),
            prior_headings=_prior_headings,
            attribute_rows=_attribute_rows_for(
                heading=row.heading,
                extra_text=f"{row.content_brief or ''} {' '.join(row.key_theses or [])}",
                exclude_text=" ".join(row.constraints or []),
            ),
            competitor_codes=competitor_codes,
            coverage_brief_text=(
                competitor_coverage_agent_mod.render_coverage_brief(_cov_item) if _cov_item else None
            ),
            coverage_format=_cov_item.get("format") if _cov_item else None,
            table_headings=block_b.table_headings,
            extra_do_not_say=_discontinued_do_not_say(row.must_use_facts),
        )
        passage_format_by_heading[row.heading] = ctx.passage_format.value

        prev_passage = prev_passage_by_heading.get(row.heading)
        missing_phrases = missing_phrases_by_heading.get(row.heading)
        style_issues = style_issues_by_heading.get(row.heading)
        fact_issues = fact_issues_by_heading.get(row.heading)

        if (
            prev_passage is not None and retry_scope is not None
            and row.heading not in missing_phrases_by_heading
            and row.heading not in style_issues_by_heading
            and row.heading not in fact_issues_by_heading
        ):
            # Вне scope этого ретрая — переиспользуем текст как есть, ни одного
            # LLM-вызова не тратим (см. докстринг previous_artifact/retry_scope выше).
            draft_text = prev_passage.text
            passage_drafts.append((row, draft_text))
            audit_targets.append((f"content::{row.heading}", draft_text))
            _prior_headings.append(row.heading)
            generated_tables.extend(prev_tables_by_heading.get(row.heading, []))
        elif missing_phrases and prev_passage is not None and hasattr(passage_writer, "revise_passage"):
            # В scope — ПРАВКА уже готового текста под конкретную, названную
            # причину (не write_passage с нуля, см. build_passage_revision_user_content).
            draft = passage_writer.revise_passage(
                heading=row.heading, previous_text=prev_passage.text,
                missing_citation_phrases=missing_phrases, rules=rules_passage,
            )
            audit_targets.append((f"content::{row.heading}", draft.text))
            passage_drafts.append((row, draft.text))
            _prior_headings.append(row.heading)
            generated_tables.extend(
                passage_writer_agent_mod.draft_tables_to_table_blocks(
                    draft.tables, heading=row.heading,
                    table_type=_table_type_for_format(passage_format_by_heading.get(row.heading)),
                )
            )
        elif style_issues and prev_passage is not None and hasattr(passage_writer, "revise_passage_style"):
            # В scope ретрая gate_c_to_d по правилу 2.15 (см. schemas.common.NATURALNESS_RETRY_TAG) —
            # та же точечная правка, что у цитатных фраз выше, другим методом/промптом.
            draft = passage_writer.revise_passage_style(
                heading=row.heading, previous_text=prev_passage.text,
                issues=style_issues, rules=rules_passage,
            )
            audit_targets.append((f"content::{row.heading}", draft.text))
            passage_drafts.append((row, draft.text))
            _prior_headings.append(row.heading)
            generated_tables.extend(
                passage_writer_agent_mod.draft_tables_to_table_blocks(
                    draft.tables, heading=row.heading,
                    table_type=_table_type_for_format(passage_format_by_heading.get(row.heading)),
                )
            )
        elif fact_issues and prev_passage is not None and hasattr(passage_writer, "revise_passage_fact"):
            # В scope ретрая gate_d_to_e по UNVERIFIED text_claims (правило 3.11, см.
            # schemas.common.UNVERIFIED_FACT_RETRY_TAG) — Block D откатывает СЮДА, не
            # на себя, потому что заявка не может исправиться перегенерацией Block D.
            draft = passage_writer.revise_passage_fact(
                heading=row.heading, previous_text=prev_passage.text,
                claims=fact_issues, rules=rules_passage,
            )
            audit_targets.append((f"content::{row.heading}", draft.text))
            passage_drafts.append((row, draft.text))
            _prior_headings.append(row.heading)
            generated_tables.extend(
                passage_writer_agent_mod.draft_tables_to_table_blocks(
                    draft.tables, heading=row.heading,
                    table_type=_table_type_for_format(passage_format_by_heading.get(row.heading)),
                )
            )
        else:
            draft = passage_writer.write_passage(
                heading=row.heading,
                formula=row.formula.value if row.formula else None,
                gsc_axis_name=row.gsc_axis_ref,
                gsc_axis_keywords=axis_keywords,
                vertex_hints=vertex_hints,
                key_facts=_facts_for(_drop_non_status_discontinued_facts(row.must_use_facts)),
                is_top3_by_impr=row.heading in top3_headings,
                rules=rules_passage,
                content_brief=row.content_brief,
                key_theses=row.key_theses,
                constraints=row.constraints,
                sibling_briefs=_siblings_excluding(row.heading),
                passage_format=ctx.passage_format.value,
                coverage_brief_text=ctx.coverage_brief_text or None,
                attribute_lines=ctx.attribute_lines,
                must_answer_questions=ctx.must_answer_questions,
                reader_position=ctx.reader_position,
                already_covered_headings=ctx.already_covered_headings,
                len_band=ctx.len_band,
                do_not_say=ctx.do_not_say,
                citation_phrases=citation_phrases_by_heading.get(row.heading),
                triplet_hints=real_triplet_hints_by_heading.get(row.heading) or triplet_hints,
                opposition_hints=opposition_hints, homonym_hints=homonym_hints,
                brand_spelling=brand_spelling,
            )
            audit_targets.append((f"content::{row.heading}", draft.text))
            passage_drafts.append((row, draft.text))
            _prior_headings.append(row.heading)
            generated_tables.extend(
                passage_writer_agent_mod.draft_tables_to_table_blocks(
                    draft.tables, heading=row.heading,
                    table_type=_table_type_for_format(passage_format_by_heading.get(row.heading)),
                )
            )

    # --- FAQ (2.5): курированный аутлайн из Block B (outline_builder_agent.py —
    # видит все вопросы разом и схлопывает near-duplicate по смыслу), либо, если
    # его нет (Stub-тесты/старые артефакты без outline), старый путь через
    # A.4/A.13 + generic-заглушки ---
    # FAQ-ответ: короткий формат (SHORT_DEFINITION через is_faq), сам вопрос —
    # это must_answer_question, объём — минорный. Фрагментов конкурентов по оси
    # нет (у FAQ нет gsc_axis_ref), но атрибуты/запрет-лист передаём.
    def _faq_ctx(question: str) -> "passage_context_mod.PassageContext":
        return passage_context_mod.build_passage_context(
            block_a=block_a, heading=question, axis_keywords=[],
            formula=None, role="baseline", impr_pct=None, is_top3=False,
            position_index=0, total_sections=0, prior_headings=_prior_headings,
            attribute_rows=_attribute_rows_for(heading=question), competitor_codes=competitor_codes, is_faq=True,
            extra_do_not_say=list(discontinued_entities.keys()),
        )

    def _write_faq(question: str, own_facts: list[str] | None, brief: str | None) -> str:
        ctx = _faq_ctx(question)
        passage_format_by_heading[f"FAQ: {question}"] = ctx.passage_format.value
        draft = passage_writer.write_passage(
            heading=question, formula=None, gsc_axis_name=None, gsc_axis_keywords=[],
            vertex_hints=vertex_hints,
            key_facts=(
                _facts_for(_drop_non_status_discontinued_facts(own_facts)) if own_facts is not None else key_facts
            ),
            is_top3_by_impr=False, rules=rules_passage, content_brief=brief,
            sibling_briefs=_siblings_excluding(f"FAQ: {question}"),
            passage_format=ctx.passage_format.value, attribute_lines=ctx.attribute_lines,
            must_answer_questions=[question if question.strip().endswith("?") else question.strip() + "?"],
            len_band=ctx.len_band, do_not_say=ctx.do_not_say, brand_spelling=brand_spelling,
        )
        audit_targets.append((f"faq::{question}", draft.text))
        return draft.text

    if block_b.faq_outline:
        faq_answers: list[tuple[str, str]] = []
        for entry in block_b.faq_outline[:8]:
            faq_answers.append((entry.question, _write_faq(entry.question, entry.must_use_facts, entry.content_brief)))

        # FaqBlock требует min_length=3 (схема) — outline_builder имеет право
        # курировать план короче исходных кандидатов (докстринг block_b_rules.md:
        # "курированный FAQ-план — обычно КОРОЧЕ faq_candidate_questions"), и
        # реальный прогон 2026-09-17 показал, что схлопывание может уйти ниже 3
        # (легитимный дедуп 20 near-duplicate кандидатов, не ошибка модели) —
        # раньше это падало необработанным ValidationError прямо на конструкторе
        # FaqBlock, роняя весь процесс без единого шанса на retry (создание
        # артефакта, не гейт). Добираем тем же fallback-источником, что и полное
        # отсутствие плана ниже — не выдумываем вопросы заново.
        if len(faq_answers) < 3:
            existing = {q for q, _ in faq_answers}
            for question in _faq_questions_from_block_a(block_a) + [
                t.format(q=main_entity) for t in _FALLBACK_FAQ_TEMPLATES
            ]:
                if len(faq_answers) >= 3:
                    break
                if question in existing:
                    continue
                existing.add(question)
                faq_answers.append((question, _write_faq(question, None, None)))
    else:
        faq_questions = _faq_questions_from_block_a(block_a)
        fallback_idx = 0
        while len(faq_questions) < 3 and fallback_idx < len(_FALLBACK_FAQ_TEMPLATES):
            candidate = _FALLBACK_FAQ_TEMPLATES[fallback_idx].format(q=main_entity)
            if candidate not in faq_questions:
                faq_questions.append(candidate)
            fallback_idx += 1
        faq_questions = faq_questions[:8]

        faq_answers = []
        for question in faq_questions:
            faq_answers.append((question, _write_faq(question, None, None)))

    faq = C.FaqBlock(
        questions=[C.FaqQuestion(question=q, answer=a) for q, a in faq_answers]
    )

    # --- Семантический аудит всех собранных пассажей ОДНИМ batch-проходом ---
    audit_labels = [lbl for lbl, _ in audit_targets]
    audit_results = _run_batch_audit(passage_auditor, audit_targets, rules_audit)
    audits_by_label = dict(zip(audit_labels, audit_results))
    for label, result in zip(audit_labels, audit_results):
        if label.startswith("content::"):
            disp = label[len("content::") :]
        elif label.startswith("faq::"):
            disp = "FAQ: " + label[len("faq::") :]
        else:
            disp = label
        _record_audit(disp, result)

    # Обёртка для секций без GSC-оси (baseline + структурные H2): тот же
    # обогащённый вход, но без фрагментов-по-оси. fmt переопределяет формат там,
    # где он предопределён ролью (сравнение/сценарии), иначе — эвристика по заголовку.
    def _write_sectionless(
        heading: str, *, fmt: str | None, format_key: str, own_facts: list[str] | None = None,
    ) -> "passage_writer_agent_mod.PassageDraft":
        ctx = passage_context_mod.build_passage_context(
            block_a=block_a, heading=heading, axis_keywords=[],
            formula=None, role="baseline", impr_pct=None, is_top3=False,
            position_index=0, total_sections=0, prior_headings=_prior_headings,
            attribute_rows=_attribute_rows_for(heading=heading), competitor_codes=competitor_codes,
            extra_do_not_say=list(discontinued_entities.keys()),
        )
        chosen = fmt or ctx.passage_format.value
        passage_format_by_heading[format_key] = chosen
        return passage_writer.write_passage(
            # key_facts=key_facts (весь непрофильтрованный пул) был здесь раньше —
            # найденный баг (2026-09-25, прогон legalbet_freebet_bez_depozita):
            # структурные/baseline-секции обходили _facts_for/_pick_unassigned
            # (least-used-first + подтверждение консенсусом конкурентов, см. их
            # докстринг выше), которым пользуются content_rows/FAQ — поэтому
            # Методология/Отв.игра/Источники/Сравнение могли независимо "открыть"
            # одни и те же самые заметные факты (гарантия, 18+) без дедупликации
            # со всем остальным текстом страницы. Теперь делят один общий счётчик
            # использования с content-H2 и FAQ.
            heading=heading, formula=None, gsc_axis_name=None, gsc_axis_keywords=[],
            vertex_hints=vertex_hints, key_facts=_facts_for(own_facts), is_top3_by_impr=False, rules=rules_passage,
            sibling_briefs=_siblings_excluding(heading), passage_format=chosen,
            attribute_lines=ctx.attribute_lines, len_band=ctx.len_band, do_not_say=ctx.do_not_say,
            brand_spelling=brand_spelling,
        )

    # --- Product-YMYL (5.1f) и Decision Support (5.1h) секции — те же 5 строк
    # Skeleton'а, что дают product_ymyl_5_1f/decision_support_5_1h ниже в "Таблицы",
    # но САМ ТЕКСТ этих H2 (не только спецификация таблицы) раньше нигде не
    # генерировался: content_rows выше берёт только role==CONTENT, а эти 5 строк
    # (PRODUCT_COMPARISON/PROS_CONS/SUPPORT_CONTACTS/DECISION_WHEN_NOT/
    # DECISION_SCENARIOS) — реальные H2 из Skeleton, которые до этой правки молча
    # оставались без текста на странице. Найдено по прямому замечанию пользователя
    # о слишком коротком выходном тексте.
    #
    # ПОРЯДОК (2026-09-25, реальный найденный баг на прогоне legalbet_freebet_
    # bez_depozita): rules/block_b_rules.md:99-100 задаёт порядок content-H2 ->
    # 5.1f -> 5.1h -> FAQ -> Методология -> Отв.игра -> Источники — структурные
    # секции ДО non-FAQ baseline. block_b.skeleton уже приходит в этом порядке
    # (baseline_builder.assemble_full_skeleton), но этот метод строил
    # baseline_sections в ОБРАТНОМ порядке (сначала Методология/Отв.игра/
    # Источники, потом 5.1f/5.1h) — на реальной странице сравнение/плюсы-минусы
    # оказывались ПОСЛЕ дисклеймера/источников, что editor_agent ловил как
    # разрыв читательской логики на каждом прогоне (не LLM-каприз, детерминированный
    # код-баг). Цикл структурных секций теперь идёт первым.
    baseline_sections: list["C.BaselineSectionContent"] = []
    for row in block_b.skeleton:
        if row.role not in _STRUCTURAL_ROLES:
            continue
        own_facts = (
            _diagnostic_facts_for_failure_section(key_facts)
            if row.role == B.SkeletonSectionRole.FAILURE_DIAGNOSIS else None
        )
        draft = _write_sectionless(
            row.heading, fmt=_STRUCTURAL_ROLE_FORMAT.get(row.role), format_key=row.heading,
            own_facts=own_facts,
        )
        baseline_sections.append(
            C.BaselineSectionContent(
                section_type=row.heading, text=draft.text, word_count=counters_mod.count_words(draft.text)
            )
        )
        # Эти секции (сравнение/сценарии выбора) — самое естественное место для
        # LLM-таблиц (2.4), поэтому их draft.tables тоже собираются сюда, не
        # только у content_rows выше — тот же паттерн, найденный по замечанию
        # пользователя о том, что текст не форматируется.
        _table_type = _table_type_for_format(_STRUCTURAL_ROLE_FORMAT.get(row.role))
        generated_tables.extend(
            passage_writer_agent_mod.draft_tables_to_table_blocks(
                draft.tables, heading=row.heading, table_type=_table_type,
            )
        )

    # --- Non-FAQ baseline-секции (5.1d: Методология / Отв.игра / Источники) ---
    for entry in block_b.baseline_sections:
        if entry.section_type == B.BaselineSectionType.FAQ:
            continue
        draft = _write_sectionless(entry.heading, fmt=None, format_key=entry.heading)
        baseline_sections.append(
            C.BaselineSectionContent(
                section_type=entry.section_type.value, text=draft.text, word_count=counters_mod.count_words(draft.text)
            )
        )

    # --- Полный текст страницы (для цитатных групп / технических меток / антипаттернов) ---
    full_text = "\n".join(
        [title, h1, meta_description, lead_draft.text]
        + [text for _, text in passage_drafts]
        + [a for _, a in faq_answers]
        + [b.text for b in baseline_sections]
    )

    # citation_rows уже посчитан выше (нужен был до цикла генерации пассажей).
    citation_checks = [
        C.CitationGroupOccurrence(
            phrase=row["phrase"],
            impr_sum=row.get("impr_sum", 0),
            min_required=counters_mod.min_required_occurrences(row.get("impr_sum", 0)),
            found_count=counters_mod.count_citation_occurrences(full_text, row["phrase"]),
        )
        for row in citation_rows
    ]

    # --- Собрать финальные Passage с citation_groups (общие для страницы) и hook,
    #     скорректированным семантическим аудитом (countable AND semantic) ---
    passages: list["C.Passage"] = []
    for row, text in passage_drafts:
        semantic = audits_by_label.get(f"content::{row.heading}", _DEFAULT_AUDIT)
        sentences = counters_mod.split_sentences(text)
        atomic = counters_mod.build_atomic_answer_check(sentences[0] if sentences else text, all_brands)

        is_top3 = row.heading in top3_headings
        hook_present_countable = len(sentences) >= 2
        hook_present = hook_present_countable and semantic.hook_present and semantic.hook_quality_ok
        hook = C.HookCheck(
            is_required=is_top3, present=hook_present, hook_text=sentences[1] if hook_present_countable else None
        )

        axis = axes_by_name.get(row.gsc_axis_ref) if row.gsc_axis_ref else None
        axis_word = _pick_axis_word(axis, vertex_words)
        found_anchor = (
            counters_mod.find_bm25tp_anchor(
                text, row.gsc_axis_ref or row.heading, vertex_words, axis_word, thematic_catalog
            )
            if axis and axis_word
            else None
        )
        bm25 = found_anchor or C.Bm25TpAnchorCheck(gsc_axis_ref=row.gsc_axis_ref or row.heading)

        thematic_env = counters_mod.find_thematic_environment(text, target_query, thematic_catalog)
        axis_keywords = axis.get("axis_keywords") if axis else None
        snippet_score = counters_mod.best_snippet_sentence_score(text, axis_keywords or query_words)
        antipattern = counters_mod.count_antipatterns(text, competitor_codes, competitor_brands)

        audit = C.PassageAuditCriteria(
            atomic_answer=atomic, hook=hook, bm25tp_anchor=bm25, citation_groups=citation_checks,
            thematic_environment=thematic_env, snippet_sentence_score=snippet_score, antipattern=antipattern,
            # naturalness_ok=True гейтуется отдельно (не просто "issues пуст") — реальный
            # прогон (legalbet_vse_promokodi, 2026-09-21) показал, что passage_auditor
            # иногда пишет в naturalness_issues ПОЯСНЕНИЕ "императив допустим по 2.15,
            # нарушения нет", а не сам факт нарушения — gate_c_to_d ищет буквальную
            # подстроку "2.15" в этом поле (см. orchestrator/gates.py), и без этого фильтра
            # такое пояснение ложно триггерило retry/эскалацию на разделе, где на самом
            # деле всё в порядке. naturalness_ok — единственное поле, которое уже надёжно
            # различает "есть нарушение" от "нет" (см. _record_audit выше, `if not
            # result.naturalness_ok`), поэтому issues персистятся только вместе с ним.
            naturalness_issues=semantic.naturalness_issues if not semantic.naturalness_ok else [],
        )
        chosen_fmt = passage_format_by_heading.get(row.heading)
        passages.append(
            C.Passage(
                h2_ref=row.heading, formula_used=row.formula,
                passage_format=C.PassageFormat(chosen_fmt) if chosen_fmt else None,
                text=text, audit=audit, canonical_predicate=None,
            )
        )

    # --- Таблицы (2.4): сгенерированные LLM (реальное содержимое) + там, где
    # структура уже гарантирована Block B (только row_count/col_count, без ячеек) ---
    tables: list["C.TableBlock"] = list(generated_tables)
    comparison_spec = block_b.product_ymyl_5_1f.get("comparison")
    if isinstance(comparison_spec, B.ComparisonTableSpec):
        tables.append(
            C.TableBlock(
                table_type=C.TableType.COMPARISON,
                row_count=comparison_spec.competitors_in_table,
                col_count=comparison_spec.parameters_count + 1,
            )
        )
    pros_cons_spec = block_b.product_ymyl_5_1f.get("pros_cons")
    if isinstance(pros_cons_spec, B.ProsConsTableSpec):
        tables.append(C.TableBlock(table_type=C.TableType.DIAGNOSTIC, row_count=pros_cons_spec.rows_count, col_count=2))
    scenario_spec = block_b.decision_support_5_1h.scenario_table
    if scenario_spec is not None:
        tables.append(
            C.TableBlock(
                table_type=C.TableType.DECISION, heading="Таблица сценариев выбора",
                row_count=len(scenario_spec.rows), col_count=3,
            )
        )

    # --- 6 стратегических мест (2.7b) ---
    strategic_places = [
        counters_mod.check_strategic_place(C.StrategicPlace.TITLE, title, query_words),
        counters_mod.check_strategic_place(C.StrategicPlace.H1, h1, query_words),
        counters_mod.check_strategic_place(C.StrategicPlace.LEAD, lead_draft.text, query_words),
        counters_mod.check_strategic_place(
            C.StrategicPlace.FIRST_H2_OF_SECTION, content_rows[0].heading if content_rows else "", query_words
        ),
        counters_mod.check_strategic_place(
            C.StrategicPlace.ONE_FAQ_ANSWER, faq_answers[0][1] if faq_answers else "", query_words
        ),
        counters_mod.check_strategic_place(C.StrategicPlace.META_DESCRIPTION, meta_description, query_words),
    ]

    technical_markers = counters_mod.check_technical_markers(full_text)
    page_level_antipattern = counters_mod.count_antipatterns(full_text, competitor_codes, competitor_brands)
    toc = _build_toc(content_rows, block_a.niche_config.niche.page_type)

    artifact = C.BlockCArtifact(
        meta=C.ArtifactMeta(
            page_slug=page_slug, block=PipelineBlock.C, revision=revision,
            page_type=block_a.niche_config.niche.page_type,
        ),
        title=title, meta_description=meta_description, h1=h1,
        lead=lead, passages=passages, faq=faq, tables=tables,
        antifake_markers=[], baseline_sections=baseline_sections,
        strategic_places=strategic_places, technical_markers=technical_markers,
        page_level_antipattern=page_level_antipattern, toc=toc,
    )

    # Кросс-пассажное дублирование тезисов (код-чек, без LLM) — ранний сигнал
    # прямо в warnings гейта C->D, до Блоков D/E.
    redundancy = redundancy_mod.build_from_block_c(artifact)
    for pair in redundancy.redundant_pairs:
        tag = "сильно дублируют друг друга" if pair.strong else "пересекаются тезисами"
        semantic_warnings.append(
            f"redundancy: «{pair.label_a}» и «{pair.label_b}» {tag} "
            f"(containment {pair.containment:.0%})"
        )
    for dup in redundancy.duplicate_sentences:
        semantic_warnings.append(
            f"redundancy: предложение повторяется дословно в {dup.labels}: «{dup.sentence[:80]}…»"
        )

    # Финальный проход «главреда» по всей собранной статье (1 LLM-вызов, опционально).
    if editor is not None:
        # 2026-09-26 баг: article_text ни разу не включал содержимое `tables` — редактор
        # видел только прозу пассажей/baseline-секций и системно принимал реально
        # заполненные таблицы (генерируются в `tables` выше, до этого блока) за
        # "физически отсутствующие", блокируя гейт ложноположительно. Таблица привязана
        # к заголовку через TableBlock.heading — та же связка, что уже использует
        # integrations/docx_export.py (сопоставление по h2_ref/section_type).
        tables_by_heading: dict[str, list["C.TableBlock"]] = {}
        for t in tables:
            if t.heading:
                tables_by_heading.setdefault(t.heading, []).append(t)

        def _table_lines(heading: str) -> list[str]:
            out: list[str] = []
            for t in tables_by_heading.get(heading, []):
                if not t.rows:
                    continue
                out.append("")
                out += [" | ".join(cell.text for cell in row.cells) for row in t.rows]
            return out

        article_lines = [f"TITLE: {title}", f"H1: {h1}", "", f"LEAD: {lead_draft.text}", ""]
        for row, text in passage_drafts:
            article_lines += [f"## {row.heading}", text] + _table_lines(row.heading) + [""]
        for q, a in faq_answers:
            article_lines += [f"### FAQ: {q}", a, ""]
        for b in baseline_sections:
            article_lines += [f"## {b.section_type}", b.text] + _table_lines(b.section_type) + [""]
        report = editor.review_article(article_text="\n".join(article_lines), rules=rules_audit)
        if report.severity and report.severity != "ok":
            semantic_warnings.append(f"editor[{report.severity}]: {report.overall_assessment}".strip())
        for issue in report.structural_issues:
            semantic_warnings.append(f"editor/structure: {issue}")
        for rt in report.redundant_theses:
            semantic_warnings.append(f"editor/redundancy: «{rt.thesis}» -> {rt.sections}")
        for glitch in report.glitches:
            semantic_warnings.append(f"editor/glitch: {glitch}")
        # Персистится в артефакте (не только warning-строкой) — см. докстринг
        # EditorReviewSummary: gate_c_to_d теперь реально читает severity.
        artifact = artifact.model_copy(update={
            "editor_review": C.EditorReviewSummary(
                severity=report.severity, overall_assessment=report.overall_assessment,
            )
        })

    return artifact, semantic_warnings


def run_block_c(**kwargs) -> tuple["C.BlockCArtifact", "gates_mod.GateResult"]:
    """Удобная обёртка: собрать артефакт, прогнать гейт C->D, приложить warnings
    аудитора + кросс-пассажного redundancy-чека + (если передан editor) главреда."""
    artifact, semantic_warnings = build_block_c_artifact(**kwargs)
    gate_result = gates_mod.gate_c_to_d(artifact)
    if semantic_warnings:
        gate_result = gate_result.model_copy(update={"warnings": [*gate_result.warnings, *semantic_warnings]})
    return artifact, gate_result
