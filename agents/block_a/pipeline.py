"""
Пайплайн Блока A: коллекторы + код-экстракторы + classifier_agent.py -> BlockAArtifact.

Реализованные секции (реальные данные -> реальный алгоритм/LLM-вызов):
  a1_gsc_axes      <- collector_gsc + classifier_agent.classify_axes (1.4c/1.4d)
                      + axis_matrix.classify_axes_batch (1.4h, чистый код, после a6)
  a3_citation_groups <- citation_group_builder.build_citation_groups (2.2c, чистый
                      код, топ-15 биграмм/триграмм из GSC-хвостов по impr-весу)
  a6_csm           <- collector_competitors + classifier_agent.classify_headings (1.4f)
  a7_vertices      <- vertex_extractor (1.4i, чистый код)
  a9_predicate_map <- predicate_extractor (9.9, чистый код)
  a10_bold_families<- bold_family_builder (9.10, чистый код)
  a11_gap_map      <- classifier_agent.detect_gaps (1.5)
  a13_question_map <- question_map_builder.build_question_map (1.4j, чистый код;
                      GSC-вопросы + заголовки-вопросы конкурентов; PAA/имплицитные
                      вопросы не реализованы — см. докстринг схемы)
  a5_pfs           <- pfs_builder.build_pfs_rows (1.4b-EXT Слой 3 OSL, чистый код;
                      требует official_source_domain параметром вызова — без него
                      секция остаётся available=False; см. докстринг pfs_builder.py
                      про сужение "text_bolds вместо полного сниппета" и реальный
                      найденный кейс подмены брендов на проекте BetBoom)
  a16_featured_snippets <- collector_serp.featured_snippet_rows (9.5c, чистый код;
                      FS->H2 сопоставление и метрика FSM.1 — в Block E, см.
                      agents/block_e/fspe_aio_metrics.compute_fsm1)

Порядок важен: класс 1.4h считается ПОСЛЕ a6 (нужно competitor_coverage из CSM),
поэтому axes_data строится в два прохода — сперва без класса (LLM-группировка),
потом класс дописывается, когда посчитано покрытие конкурентами по каждой оси.

НЕ реализовано в этом проходе (осознанно, не имитация): a2_catalog полностью —
только узкий срез "чужие промокоды" (T20/DO_NOT_MENTION) для антипаттерна 2.6b,
не полный T1-T26 каталог (1.4b); a4_paa_map (правило 1.4j частично закрывает ту
же нужду через a13_question_map — GSC-вопросы + вопросы конкурентов, но
настоящего PAA-блока SERP здесь по-прежнему нет). Эти секции остаются
FlexibleSection(available=False)/узким срезом — честнее, чем строить на неполных данных.

Ограничение источника для GAP detection (1.5) и predicate extraction (9.9):
bbbold.xlsx содержит только text_bolds (подсвеченные фрагменты), не полный текст
сниппета — то, что 1.4b-EXT называет "Слой 1", не "Слой 2". Оба правила по
формулировке ожидают полные сниппеты/предложения; здесь они получают только
bold-фрагменты, что снижает полноту (особенно для predicate-детектора: меньше
контекста вокруг вершины). Указано явно, не скрыто.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import axis_matrix as axis_matrix_mod
import bold_anchor_overlay as bold_anchor_overlay_mod
import citation_group_builder as citation_group_builder_mod
import collector_competitors as collector_competitors_mod
import collector_gsc as collector_gsc_mod
import collector_serp as collector_serp_mod
import pivot_decision as pivot_decision_mod
import catalog_builder as catalog_builder_mod
import pfs_builder as pfs_builder_mod
import predicate_extractor as predicate_extractor_mod
import question_map_builder as question_map_builder_mod
import vertex_extractor as vertex_extractor_mod
import classifier_agent as classifier_agent_mod
import attribute_map_agent as attribute_map_agent_mod

from intent_library import coverage_matrix as intent_coverage_mod
from intent_library import store as intent_store_mod

from schemas import block_a as A
from schemas.common import PipelineBlock

from orchestrator import gates as gates_mod

from fact_library import generator_feed as fl_generator_feed_mod
from fact_library import normalize as fl_normalize_mod
from fact_library import store as fl_store_mod

_WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)

# niche_config.niche.vertical — человекочитаемое поле (NicheMeta.vertical docstring:
# "беттинг / МФО / страхование / медицина / e-com / ..."), а library/<vertical>/ и
# intent_library используют латинский слаг (пример: intent_library_vertical="betting"
# в тестах/run-скриптах, library/betting/intents.json). Явного fact_library_vertical
# параметром функции не заводим (в отличие от intent_library_vertical) — раз слаг для
# ниши один и тот же на все вызовы, проще держать маленький alias-словарь здесь, чем
# требовать от каждого текущего run-скрипта проекта передавать ещё один аргумент,
# чтобы автослияние ниже реально сработало на существующих проектах (см. niche.vertical
# ="беттинг" в scripts/run_end_to_end_legalbet_bookmakers_hub.py и во всех niche_config
# существующих проектов). Новая ниша с латинским vertical сразу совпадёт без правки.
_VERTICAL_SLUG_ALIASES: dict[str, str] = {
    "беттинг": "betting",
}


def _fact_library_vertical_slug(niche_vertical: str) -> str:
    return _VERTICAL_SLUG_ALIASES.get(niche_vertical.strip().lower(), niche_vertical)


def _resolve_fact_library_entity(vertical: str, niche_config: "A.NicheConfig") -> str | None:
    """
    generator_feed.derive_target отдаёт entity_frame.main_entity ЦЕЛИКОМ (напр.
    'промокод BetBoom', а не просто 'BetBoom') — точного совпадения со слагом
    бренда в library/<vertical>/ обычно нет, хотя бренд-факты там реально есть
    (реальный кейс: страница промокода BetBoom, library/betting/betboom/facts.jsonl
    существует, но без этого резолва подмешивался бы только _generic). Ищем среди
    уже накопленных в библиотеке сущностей ту, чей слаг входит подстрокой в слаг
    main_entity (транслит+casefold, fact_library/normalize.py — тот же нормализатор,
    что строит id факта). Без совпадения — None, merge_into_pfs_section всё равно
    подмешает хотя бы _generic (см. pfs_rows: entity=None -> не падает).
    """
    _, raw_entity = fl_generator_feed_mod.derive_target(niche_config)
    if not raw_entity:
        return None
    raw_slug = fl_normalize_mod.entity_slug(raw_entity)
    for candidate in fl_store_mod.list_entities(vertical):
        if candidate is not None and fl_normalize_mod.entity_slug(candidate) in raw_slug:
            return candidate
    return None


def _tokenize(text: str) -> set[str]:
    return set(_WORD_RE.findall(text.lower()))


def build_block_a_artifact(
    *,
    page_slug: str,
    niche_config: "A.NicheConfig",
    gsc_export_path: str | Path | None,
    serp_export_path: str | Path | None,
    competitor_page_paths: list[str | Path],
    classifier: classifier_agent_mod.ClassifierClient,
    revision: int = 1,
    max_tail_queries_for_classifier: int = 80,
    extra_serp_rows: list | None = None,
    extra_competitor_pages: list | None = None,
    official_source_domain: str | None = None,
    attribute_map_client: "attribute_map_agent_mod.AttributeMapClient | None" = None,
    paa_questions: list[str] | None = None,
    consensus_min_coverage: int | None = None,
    intent_library_vertical: str | None = None,
) -> "A.BlockAArtifact":
    rules = classifier_agent_mod.load_rules_slice()
    entity_words = _tokenize(niche_config.entity_frame.main_entity)

    gsc_rows: list = []
    total_impr = 0
    a1_section = A.FlexibleSection(available=False)
    a2_section = A.FlexibleSection(available=False)
    a3_section = A.FlexibleSection(available=False)
    a5_section = A.FlexibleSection(available=False)
    a7_section = A.FlexibleSection(available=False)
    a9_section = A.FlexibleSection(available=False)
    a12_section = A.FlexibleSection(available=False)

    # Поднято сюда, ДО блока A.1 ниже (2026-09-24, 2.1 адаптации legalbet-skill):
    # classify_axes() теперь получает bold_terms — харвест-подсветки, добытые
    # ДО генерации, а не только собранные в a9/a10 секциях ниже по функции. Сам
    # serp_rows и его дальнейшая обработка (a6/a9/a10/a11/a16) остаются на
    # прежнем месте ниже — здесь только достаточно рано инициализировать
    # переменную и разобрать офлайн-файл, если он есть.
    serp_rows: list = list(extra_serp_rows or [])
    if serp_export_path is not None:
        serp_rows = serp_rows + collector_serp_mod.parse_serp_bold_export(serp_export_path)
    # Сырые bold-фрагменты (не короткие термины — bold_text_corpus отдаёт то, что
    # реально подсвечено в сниппете, вплоть до фразы), обрезаны до 80 символов
    # и ограничены 30 штуками ради размера промпта — сэмпл, не полный харвест.
    bold_terms_for_classifier = sorted({t[:80] for t in collector_serp_mod.bold_text_corpus(serp_rows) if t})[:30]
    highlight_magnitudes_data: list[dict] = []

    if gsc_export_path is not None:
        gsc_rows = collector_gsc_mod.parse_gsc_export(gsc_export_path)
        total_impr = collector_gsc_mod.total_impressions(gsc_rows)
        core_vertex = collector_gsc_mod.find_core_vertex(gsc_rows)

        # A.1 — оси (1.4c/1.4d), LLM-классификация хвостов по правилам
        tail_queries = [r.query for r in gsc_rows if r != core_vertex][:max_tail_queries_for_classifier]
        axes_batch = classifier.classify_axes(
            target_query=niche_config.target.target_query, tail_queries=tail_queries, rules=rules,
            bold_terms=bold_terms_for_classifier,
        )
        highlight_magnitudes_data = [
            {"term": m.term, "magnitude": m.magnitude, "target_section_hint": m.target_section_hint}
            for m in axes_batch.highlight_magnitudes
        ]
        impr_by_query = {r.query: r.impressions for r in gsc_rows}
        axes_data = []
        for axis in axes_batch.axes:
            axis_impr = sum(impr_by_query.get(q, 0) for q in axis.matched_queries)
            axes_data.append(
                {
                    "axis_name": axis.axis_name,
                    "axis_keywords": axis.axis_keywords,
                    "impr_sum": axis_impr,
                    "impr_pct": round(100 * axis_impr / total_impr, 2) if total_impr else 0.0,
                    "morph_groups": axis.axis_keywords,
                    "second_pass_reclassified": axis.is_hidden_core_split,
                }
            )
        a1_section = A.FlexibleSection(
            available=True,
            source="gsc_ui_export+classifier_agent",
            schema_hint="BlockA1GscAxes",
            data={
                "core_vertex_query": core_vertex.query if core_vertex else niche_config.target.target_query,
                "gsc_period_days": 28,
                "total_impr": total_impr,
                "query_count": len(gsc_rows),
                "axes": axes_data,
            },
        )

        # A.7 — вершины-биграммы (1.4i, чистый код)
        vertices = vertex_extractor_mod.extract_vertices(gsc_rows, entity_words)
        a7_section = A.FlexibleSection(
            available=True,
            source="gsc_ui_export+vertex_extractor",
            schema_hint="BlockA7Vertices",
            data={
                "vertices": [
                    {
                        "vertex": v.vertex,
                        "impr_sum": v.impr_sum,
                        "n_queries": v.n_queries,
                        "primary_h2": "",  # заполняется на этапе Skeleton (Блок B), не здесь
                    }
                    for v in vertices
                ]
            },
        )

        # A.3 — цитатные группы: топ-15 биграмм + топ-15 триграмм из GSC-хвостов
        # по impr-весу (2.2c, чистый код) — тот же GSC-источник, что и a1/a7.
        top_bigrams, top_trigrams = citation_group_builder_mod.build_citation_groups(
            gsc_rows, core_vertex_query=core_vertex.query if core_vertex else None
        )
        if top_bigrams or top_trigrams:
            a3_section = A.FlexibleSection(
                available=True,
                source="gsc_ui_export+citation_group_builder",
                schema_hint="BlockA3CitationGroups",
                data={
                    "top_bigrams": [
                        {"phrase": c.phrase, "n_words": c.n_words, "impr_sum": c.impr_sum} for c in top_bigrams
                    ],
                    "top_trigrams": [
                        {"phrase": c.phrase, "n_words": c.n_words, "impr_sum": c.impr_sum} for c in top_trigrams
                    ],
                },
            )

    # extra_serp_rows — живой сбор XMLRIVER по топ-20 запросам (см.
    # agents/block_a/live_serp_collector.py), смешивается с офлайн-файлом
    # наравне: downstream-код (a6/a9/a10/a11/a16) не знает и не должен
    # знать, откуда взялась конкретная SerpSnippetRow. serp_rows уже посчитан
    # выше (до блока A.1) — нужен там для bold_terms_for_classifier.
    a6_section = A.FlexibleSection(available=False)
    a10_section = A.FlexibleSection(available=False)
    a11_section = A.FlexibleSection(available=False)
    a16_section = A.FlexibleSection(available=False)

    # Секции ниже строятся из serp_rows целиком (файл + живой сбор смешаны выше) —
    # раньше условием было "serp_export_path задан", из-за чего extra_serp_rows без
    # файла молча не порождал a9/a10/a16 вообще, хотя данные уже были в serp_rows.
    if serp_rows:
        # A.16 — Featured Snippets конкурентов (9.5c/9.12 FSM.1), чистый код.
        # impr досчитывается из GSC-выгрузки, если она доступна (иначе остаётся 0 —
        # FSM.1 в Block E не использует impr, только сам факт FS-покрытия запроса).
        fs_rows = collector_serp_mod.featured_snippet_rows(serp_rows)
        if fs_rows:
            if gsc_rows:
                impr_by_query = {r.query: r.impressions for r in gsc_rows}
                for row in fs_rows:
                    row["impr"] = impr_by_query.get(row["query"], 0)
            a16_section = A.FlexibleSection(
                available=True,
                source="bbbold_serp_tool",
                schema_hint="BlockA16FeaturedSnippets",
                data={"rows": fs_rows},
            )

        # A.10 — bold-семьи (9.10, чистый код), требует и SERP, и GSC
        if gsc_rows:
            bold_pairs = [(r.domain, r.text_bold, r.source_class) for r in serp_rows if r.text_bold]
            from bold_family_builder import build_bold_families

            families_list = build_bold_families(bold_pairs, gsc_rows)

            use_overlay = niche_config.niche.use_bold_anchor_overlay
            vertex_strings = [v.vertex for v in vertices] if use_overlay and gsc_rows else []

            def _family_row(f) -> dict:
                row = {
                    "parent_phrase": f.parent_phrase,
                    "family_size": f.family_size,
                    "max_domains": f.max_domains,
                    "total_uses_g": f.total_uses,
                    "total_uses_y": 0,
                    "fs": f.fs,
                    "fs_adjusted": f.fs_adjusted,
                    "overlap_rank": f.overlap_rank,
                    "primary_h2": "",
                    "dominant_source_class": f.dominant_source_class,
                }
                if use_overlay:
                    row.update({
                        "forecast_keys": bold_anchor_overlay_mod.compute_forecast_keys(
                            parent_phrase=f.parent_phrase, family_size=f.family_size,
                            max_domains=f.max_domains, gsc_rows=gsc_rows,
                        ),
                        "source_of_idea": "скелет конкурента",
                        "status": "designed",
                        "contains_vertices": bold_anchor_overlay_mod.find_contains_vertices(
                            f.parent_phrase, vertex_strings
                        ),
                    })
                return row

            a10_section = A.FlexibleSection(
                available=True,
                source="bbbold_serp_tool+gsc_ui_export",
                schema_hint="BlockA10BoldFamilies",
                # highlight_magnitudes (П2 SPEC-перестройка legalbet-text, 2.1) —
                # магнитуды bold-фрагментов из того же вызова classify_axes, что и
                # оси A.1; здесь, а не отдельным полем схемы, потому что и то и
                # другое — про харвест подсветок (A.10), FlexibleSection.data и так
                # произвольный dict, схему трогать не нужно.
                data={
                    "families": [_family_row(f) for f in families_list],
                    "highlight_magnitudes": highlight_magnitudes_data,
                },
            )

            # A.9 — predicate-карта (9.9, чистый код) для топ-7 вершин
            sentences_by_domain: dict[str, list[str]] = {}
            for r in serp_rows:
                if r.text_bold:
                    sentences_by_domain.setdefault(r.domain, []).extend(
                        predicate_extractor_mod.split_sentences(r.text_bold)
                    )
            top_vertices = vertex_extractor_mod.extract_vertices(gsc_rows, entity_words)[:7]
            predicate_entries = []
            for v in top_vertices:
                stats = predicate_extractor_mod.build_vertex_predicate_stats(v.vertex, sentences_by_domain)
                predicate_entries.append(
                    {
                        "vertex": stats.vertex,
                        "competitor_tf": stats.competitor_tf,
                        "top_predicates": [{"predicate": p, "count": c} for p, c in stats.top_predicates],
                        "top_predicate_groups": [{"group": g, "weight": w} for g, w in stats.top_predicate_groups],
                        "top_objects": stats.top_objects,
                        "gap_predicate_groups": stats.gap_predicate_groups,
                        "overlap_penalty_predicates": stats.overlap_penalty_predicates,
                    }
                )
            a9_section = A.FlexibleSection(
                available=True,
                source="bbbold_serp_tool+predicate_extractor",
                schema_hint="BlockA9PredicateMap",
                data={"entries": predicate_entries},
            )

    a13_section = A.FlexibleSection(available=False)
    # extra_competitor_pages — живой фетч 1-2 URL из топ-20-запросной живой выдачи
    # (agents/block_a/live_serp_collector.py), смешивается с сохранёнными файлами
    # ниже наравне — тот же CompetitorPage, та же обработка (classify_headings,
    # body_text для hallucination_audit Block D), downstream-коду безразлично,
    # откуда страница взялась.
    pages: list = list(extra_competitor_pages or [])
    if competitor_page_paths:
        pages = pages + collector_competitors_mod.load_competitor_pages(competitor_page_paths)
    if pages:
        axis_names = [ax["axis_name"] for ax in a1_section.data.get("axes", [])] if a1_section.available else []
        competitors_data = []
        for page in pages:
            heading_texts = [h.text for h in page.headings]
            classified = classifier.classify_headings(headings=heading_texts, axes=axis_names, rules=rules)
            semantic = [c for c in classified.classifications if c.heading_class == "SEMANTIC"]
            structural = [c for c in classified.classifications if c.heading_class == "STRUCTURAL"]
            competitors_data.append(
                {
                    "competitor_name": page.domain or page.source_path,
                    "main_url": page.url or page.source_path,
                    "semantic_count": len(semantic),
                    "structural_count": len(structural),
                    "body_text": page.body_text,
                    "headings": [
                        {
                            "heading_text": c.heading_text,
                            "level": next((h.level for h in page.headings if h.text == c.heading_text), 2),
                            "heading_class": c.heading_class,
                            "mapped_axis": c.mapped_axis,
                        }
                        for c in classified.classifications
                    ],
                    "structural_completeness": "full",  # реальные сохранённые страницы, не snippet-fallback
                }
            )
        if competitors_data:
            a6_section = A.FlexibleSection(
                available=True,
                source="local_saved_pages+classifier_agent",
                schema_hint="BlockA6Csm",
                data={"competitors": competitors_data},
            )

        # A.13 — Question Map (1.4j, чистый код): GSC-вопросы + заголовки-вопросы
        # конкурентов, из тех же pages, что уже загружены для CSM выше.
        competitor_headings = [(h.level, h.text) for page in pages for h in page.headings]
        question_rows = question_map_builder_mod.build_question_map(
            gsc_rows=gsc_rows, competitor_headings=competitor_headings, paa_questions=paa_questions,
        )
        if question_rows:
            question_source_parts = ["gsc_ui_export", "local_saved_pages"]
            if paa_questions:
                question_source_parts.append("bbbold_serp_tool(PAA)")
            a13_section = A.FlexibleSection(
                available=True,
                source="+".join(question_source_parts),
                schema_hint="BlockA13QuestionMap",
                data={"questions": [q.model_dump(mode="json") for q in question_rows]},
            )

        # A.5 — Product Fact Sheet (1.4b-EXT, OSL): official-домен из SERP-выгрузки
        # приоритетнее консенсуса сторонних агрегаторов (см. докстринг pfs_builder.py
        # про реальный найденный кейс подмены брендов). brand_words исключают
        # ложные "промокоды" вида самого имени бренда (BETBOOM в подсветках) —
        # entity_words (main_entity) обычно кириллица ("бетбум"), поэтому сюда же
        # добавляется латинский домен без TLD/поддоменов (напр. "betboom.ru" -> "betboom").
        domain_words = set()
        if official_source_domain:
            domain_parts = official_source_domain.lower().split(".")
            domain_words = {p for p in domain_parts if p and p not in ("ru", "com", "net", "org")}
        # other_brand_words (2026-09-28, реальный прогон legalbet_promokod_baltbet,
        # см. докстринг pfs_builder.build_serp_consensus_promo_code_rows) — имена
        # ВСЕХ ОСТАЛЬНЫХ брендов ниши, кроме текущего, из уже существующего
        # library/<vertical>/brand_names.yaml — чтобы SERP-consensus fallback не
        # подставил чужой бренд ("BETBOOM") как "промокод" целевого бренда.
        fl_vertical_for_brands = _fact_library_vertical_slug(niche_config.niche.vertical)
        own_fl_entity = _resolve_fact_library_entity(fl_vertical_for_brands, niche_config)
        other_brand_words = {
            name for slug, name in fl_store_mod.load_brand_names(fl_vertical_for_brands).items()
            if slug != own_fl_entity
        }
        pfs_rows = pfs_builder_mod.build_pfs_rows(
            serp_rows=serp_rows, official_domain=official_source_domain,
            competitor_body_texts_by_domain={
                (page.domain or page.source_path): page.body_text for page in pages
            },
            brand_words=entity_words | domain_words,
            other_brand_words=other_brand_words,
        )
        if pfs_rows:
            a5_section = A.FlexibleSection(
                available=True,
                source="bbbold_serp_tool+local_saved_pages",
                schema_hint="BlockA5Pfs",
                data={"rows": [r.model_dump(mode="json") for r in pfs_rows]},
            )

        # A.2 catalog — узкий срез (правило 1.4b): только кластер "чужие промокоды"
        # (T20, DO_NOT_MENTION), достаточный для антипаттерна 2.6b (см. docstring
        # catalog_builder.py про полный T1-T26 каталог, который здесь НЕ строится).
        own_codes = {r.value for r in pfs_rows}
        competitor_domains = {d for d, _n in collector_serp_mod.top_competitor_domains(serp_rows)}
        foreign_codes_cluster = catalog_builder_mod.build_competitor_promo_codes_cluster(
            serp_rows=serp_rows, competitor_domains=competitor_domains,
            own_codes=own_codes, brand_words=entity_words | domain_words,
            local_page_texts=[page.body_text for page in pages if page.body_text],
        )
        if foreign_codes_cluster is not None:
            a2_section = A.FlexibleSection(
                available=True,
                source="bbbold_serp_tool+a5_pfs",
                schema_hint="BlockA2Catalog",
                data={
                    "source_query": niche_config.target.target_query,
                    "clusters": [foreign_codes_cluster.model_dump(mode="json")],
                    "official_source_domain": official_source_domain,
                },
            )

        # A.12 — Attribute Map (правило 3.12), LLM поверх A.5 PFS + консенсуса
        # конкурентов. Опциональный клиент: без него секция остаётся
        # available=False (тот же паттерн "нет источника — не выдумываем", что у
        # a5_pfs без official-домена). Значения затем аудирует E.8 буквальным
        # вхождением в финальный текст Block C; для YMYL >= 9/11 покрыто —
        # блокирующее (schemas/block_e.schema.py: AttributeCoverageCheck).
        if attribute_map_client is not None:
            ef = niche_config.entity_frame
            niche_context = f"{ef.main_entity} ({ef.entity_type}); триггер: {ef.trigger}; контекст: {ef.context}"
            competitor_excerpts = [
                {
                    "competitor_name": page.domain or page.source_path,
                    "main_url": page.url or page.source_path,
                    "body_text": page.body_text,
                }
                for page in pages
            ]
            gap_headings = [
                p.get("heading", "")
                for p in (a11_section.data.get("h2_proposals", []) if a11_section.available else [])
                if p.get("heading")
            ]
            foreign_codes = (
                list(foreign_codes_cluster.main_words) if foreign_codes_cluster is not None else []
            )
            attr_result = attribute_map_client.build_attribute_map(
                target_query=niche_config.target.target_query,
                niche_context=niche_context,
                pfs_rows=[r.model_dump(mode="json") for r in pfs_rows],
                competitor_excerpts=competitor_excerpts,
                gap_headings=gap_headings,
                foreign_codes=foreign_codes,
                rules=attribute_map_agent_mod.load_rules_slice(),
            )
            schema_rows = attribute_map_agent_mod.to_schema_rows(attr_result)
            if schema_rows:
                # Валидация до записи (ТЗ 5): rows должны пройти BlockA12AttributeMap.
                validated = A.BlockA12AttributeMap(
                    rows=[A.AttributeMapRow(**row) for row in schema_rows]
                )
                a12_section = A.FlexibleSection(
                    available=True,
                    source="a5_pfs+local_saved_pages+attribute_map_agent",
                    schema_hint="BlockA12AttributeMap",
                    data={
                        "rows": [r.model_dump(mode="json") for r in validated.rows],
                        "unresolved_classes": attr_result.unresolved_classes,
                    },
                )

    # A.11 — GAP map (1.5), LLM поверх реальных источников конкурентов. Раньше
    # строился ТОЛЬКО из SERP bold-фрагментов (bbbold.xlsx text_bolds) — проект
    # без живого/сохранённого SERP-экспорта никогда не получал этот канал вообще,
    # хотя сохранённые HTML-страницы конкурентов (competitor_page_paths) часто
    # доступны и без SERP и дают куда более полный текст, чем bold-подсветки.
    # Теперь оба источника комбинируются, когда доступны: полный текст сниппета
    # из SERP (full_text_corpus — весь <passage>, не только bold-фрагменты; см.
    # integrations/serp_client.py; bold_text_corpus остаётся резервом для офлайн
    # bbbold.xlsx, где text_full никогда не заполнен) + срезы body_text уже
    # загруженных страниц конкурентов (`pages`, глубже per-страницу). Открытый
    # анализ, не таксономия: ровно 2 H2-предложения + 1 факт от detect_gaps, все
    # со status=PENDING до ручной валидации (см. GapProposalStatus в
    # schemas/block_a.schema.py).
    #
    # Второй, отдельный источник в тот же a11 (раньше — только ручной разовый
    # скрипт per-проект, теперь штатная часть run_block_a): detect_consensus_topics
    # — инверсия detect_gaps, ищет темы, которые раскрывает БОЛЬШИНСТВО конкурентов
    # (>= consensus_min_coverage источников из a6_csm), но которых нет среди наших
    # GSC-осей. Нужен на hub/каталожных страницах, где skeleton строится по GSC-
    # спросу (axis_matrix.py) и реальный, но малообъёмный в GSC интент иначе не
    # проходит дальше NICHE_DIFFERENTIATOR (лимит 0-2 в V4) или не становится
    # осью вовсе — см. gap_approval_decisions.py в проекте legalbet_legalnye_
    # bukmekery_hub, где это делалось руками до этой правки.
    _GAP_PAGE_SNIPPET_CHARS = 3000  # срез на страницу, чтобы не раздувать промпт при многих конкурентах
    gap_snippets: list[str] = []
    if serp_rows:
        full_snippets = collector_serp_mod.full_text_corpus(serp_rows)
        gap_snippets += (full_snippets or collector_serp_mod.bold_text_corpus(serp_rows))[:50]
    gap_snippets += [page.body_text[:_GAP_PAGE_SNIPPET_CHARS] for page in pages if page.body_text]

    gap_source_parts = []
    if serp_rows:
        gap_source_parts.append("bbbold_serp_tool")
    if pages:
        gap_source_parts.append("local_saved_pages")

    gaps_batch = None
    if gap_snippets:
        gaps_batch = classifier.detect_gaps(
            target_query=niche_config.target.target_query, competitor_snippets=gap_snippets, rules=rules
        )

    consensus_proposals: list = []
    if a6_section.available:
        competitors_for_consensus = a6_section.data["competitors"]
        already_covered_headings = (
            [a["axis_name"] for a in a1_section.data.get("axes", [])] if a1_section.available else []
        )
        min_coverage = consensus_min_coverage or max(2, len(competitors_for_consensus) // 2 + 1)
        consensus_batch = classifier.detect_consensus_topics(
            target_query=niche_config.target.target_query,
            competitor_headings_by_source={
                c["competitor_name"]: [h["heading_text"] for h in c["headings"]]
                for c in competitors_for_consensus
            },
            already_covered_headings=already_covered_headings,
            min_coverage=min_coverage,
            rules=rules,
        )
        consensus_proposals = consensus_batch.proposals

    if gaps_batch is not None or consensus_proposals:
        h2_proposals = [
            {"heading": p.heading, "rationale": p.rationale, "evidence": p.evidence, "status": "PENDING"}
            for p in (gaps_batch.h2_proposals if gaps_batch is not None else [])
        ] + [
            # detect_gaps — "у конкурентов этого НЕТ вообще" — предположение, риск
            # придумать нишу-однодневку, поэтому остаётся PENDING (человек решает,
            # gap_approval_decisions.py в legalbet_legalnye_bukmekery_hub). Consensus
            # topics — обратный случай: тему УЖЕ раскрывает БОЛЬШИНСТВО конкурентов
            # (>=min_coverage, отфильтровано самим промптом detect_consensus_topics),
            # то есть это не гипотеза, а подтверждённый спрос по смыслу (не дословно —
            # см. запрос оператора после ревью пайплайна на реальном прогоне: "если
            # заголовок по смыслу есть у 2-3 конкурентов, не дословно, его нужно
            # внедрить"). Автопринятие только при coverage_count >= min_coverage
            # (двойная проверка кодом поверх самоотчёта модели, ТЗ 2.5 — не берём
            # число на веру) — иначе остаётся PENDING, как раньше.
            {
                "heading": p.heading, "rationale": p.rationale,
                "evidence": f"detect_consensus_topics: coverage={p.coverage_count}; {p.evidence}",
                "status": "ACCEPTED" if p.coverage_count >= min_coverage else "PENDING",
            }
            for p in consensus_proposals
        ]
        fact_proposal = (
            {
                "fact": gaps_batch.fact_proposal.fact,
                "rationale": gaps_batch.fact_proposal.rationale,
                "evidence": gaps_batch.fact_proposal.evidence,
                "status": "PENDING",
            }
            if gaps_batch is not None
            else None
        )
        if consensus_proposals:
            classifier_calls = "detect_gaps+detect_consensus_topics" if gaps_batch is not None else "detect_consensus_topics"
            source = "+".join(gap_source_parts) + f"+classifier_agent({classifier_calls})"
        else:
            source = "+".join(gap_source_parts) + "+classifier_agent"
        a11_section = A.FlexibleSection(
            available=True,
            source=source,
            schema_hint="BlockA11GapMap",
            data={"h2_proposals": h2_proposals, "fact_proposal": fact_proposal},
        )

    # Правило 1.4h (чистый код, axis_matrix.py) — теперь, когда a6_csm посчитан,
    # можно вычислить competitor_coverage_n по каждой оси A.1 и классифицировать.
    if a1_section.available and a6_section.available:
        competitors_data = a6_section.data["competitors"]
        competitor_count = len(competitors_data)
        updated_axes = []
        for axis in a1_section.data["axes"]:
            axis_name = axis["axis_name"]
            coverage_n = sum(
                1
                for comp in competitors_data
                if any(h["mapped_axis"] == axis_name for h in comp["headings"])
            )
            axis_with_coverage = {**axis, "competitor_coverage_n": coverage_n}
            updated_axes.append(axis_with_coverage)
        classified_axes = axis_matrix_mod.classify_axes_batch(updated_axes, competitor_count)
        a1_section = A.FlexibleSection(
            available=True,
            source=a1_section.source,
            schema_hint=a1_section.schema_hint,
            data={**a1_section.data, "axes": classified_axes},
        )

    # Шаг 2 (1.2): needs_own_page по числу fan-out осей (см. pivot_decision.py). Сам
    # список fanout_axes (переформулировки по 8 осям интентов) остаётся placeholder —
    # это отдельная LLM-задача правила 1.4, не входит в рамки этой правки (только
    # порог needs_own_page по счёту уже классифицированных 1.4h осей).
    axes_for_pivot = a1_section.data.get("axes", []) if a1_section.available else []
    fanout_axis_count = pivot_decision_mod.count_fanout_axes(axes_for_pivot)
    needs_own_page, pivot_warnings = pivot_decision_mod.decide_pivot(fanout_axis_count)

    # A.17 — Intent Coverage (ТЗ пользователя, сессия 2026-09-13, intent_library/):
    # сверяет GSC/CSR/PAA/bold-сигналы этой страницы с каталогом интентов ниши
    # (library/<vertical>/intents.json) через trigger_rules -> decision -> Page
    # Intent Set. Чистый код, без LLM (intent_library/matcher.py+trigger_rules.py).
    # Опционально: без intent_library_vertical секция остаётся available=False —
    # тот же паттерн "нет источника", что у a5_pfs/a12_attribute_map.
    a17_section = A.FlexibleSection(available=False)
    if intent_library_vertical is not None:
        intents = intent_store_mod.load_intents(intent_library_vertical)
        if intents:
            csr_headings_by_competitor = (
                {c["competitor_name"]: [h["heading_text"] for h in c["headings"]] for c in a6_section.data["competitors"]}
                if a6_section.available else {}
            )
            paa_question_texts = (
                [q["question_normalized"] for q in a13_section.data["questions"] if q.get("source") == "PAA"]
                if a13_section.available else []
            )
            bold_phrases = (
                [f["parent_phrase"] for f in a10_section.data["families"]] if a10_section.available else []
            )
            matrix = intent_coverage_mod.build_coverage_matrix(
                intents, gsc_rows=gsc_rows, total_impr=total_impr,
                csr_headings_by_competitor=csr_headings_by_competitor,
                paa_questions=paa_question_texts, bold_phrases=bold_phrases,
            )
            source_parts = [p for p, has in [
                ("gsc_ui_export", bool(gsc_rows)), ("local_saved_pages", a6_section.available),
                ("bbbold_serp_tool(PAA)", bool(paa_question_texts)), ("bbbold_serp_tool(bolds)", bool(bold_phrases)),
            ] if has]
            a17_section = A.FlexibleSection(
                available=True,
                source="+".join(source_parts) + f"+intent_library({intent_library_vertical})",
                schema_hint="BlockA17IntentCoverage",
                data={
                    "matrix": [e.model_dump(mode="json") for e in matrix],
                    "page_intent_set": intent_coverage_mod.page_intent_set(matrix),
                },
            )

    # --- fact_library авто-обогащение (ТЗ пользователя, сессия 2026-09-14: "нужно,
    # чтобы работало ВСЕГДА при генерации текста в нише беттинг", не только когда
    # run-скрипт конкретного проекта сам вручную вызвал generator_feed, как было
    # раньше у BetCity/legalbet-hub). Домешивает library/<vertical>/ в A.5 PFS
    # ПРЯМО ЗДЕСЬ, в общем коде Block A — тогда действует одинаково на ОБОИХ путях
    # входа (scripts/run_pipeline.py и historical run_end_to_end_*.py), не нужно
    # править каждый run-скрипт по отдельности.
    #
    # Безопасно для ниш без накопленной библиотеки: если library/<vertical>/ не
    # существует на диске — блок ничего не делает, a5_section не трогается.
    #
    # HUB-страницы (page_type=HUB) по смыслу перечисляют/сравнивают НЕСКОЛЬКО
    # сущностей сразу (напр. «Легальные букмекерские конторы России») — единой
    # target-сущности у них нет, поэтому берём ВСЕ сущности, накопленные в
    # библиотеке этой ниши (store.list_entities) через pfs_rows_multi (префикс
    # бренда на каждой строке). Остальные типы страниц (NICHE/PILLAR, обычно один
    # бренд/продукт) — резолвим бренд со страницы через _resolve_fact_library_entity
    # (fuzzy-match main_entity против уже накопленных в библиотеке сущностей);
    # merge_into_pfs_section сам подмешает ещё и _generic (уровень ниши), даже если
    # entity не резолвился (entity=None -> только _generic, не падает).
    fl_vertical = _fact_library_vertical_slug(niche_config.niche.vertical)
    if fl_store_mod.vertical_dir(fl_vertical).exists():
        if niche_config.niche.page_type == A.PageType.HUB:
            fl_entities = [e for e in fl_store_mod.list_entities(fl_vertical) if e is not None]
            if fl_entities:
                fl_generator_feed_mod.merge_multi_into_pfs_section(a5_section, fl_vertical, fl_entities)
            else:
                fl_generator_feed_mod.merge_into_pfs_section(a5_section, fl_vertical, None)
        else:
            fl_entity = _resolve_fact_library_entity(fl_vertical, niche_config)
            # limit=80, не дефолтные 25 (2026-09-29, реальный кейс — страница промокода
            # Балтбет: с дефолтом половина entity-фактов бренда не помещалась в топ-N
            # уже после того, как generator_feed.pfs_rows стал приоритизировать entity
            # перед niche_generic — простое увеличение потолка вместо второго знака
            # приоритета внутри entity-фактов). _key_facts_from_block_a (Block C) всё
            # равно берёт не больше 60 строк дальше по цепочке.
            fl_generator_feed_mod.merge_into_pfs_section(a5_section, fl_vertical, fl_entity, limit=80)

    artifact = A.BlockAArtifact(
        meta=A.ArtifactMeta(
            page_slug=page_slug, block=PipelineBlock.A, revision=revision, page_type=niche_config.niche.page_type,
        ),
        niche_config=niche_config,
        pivot_decision=A.PivotDecision(
            needs_own_page=needs_own_page,
            fanout_axes=[
                A.FanOutAxisEntry(
                    axis_type=A.FanOutAxisType.DEFINITIONAL,
                    reformulation=f"что такое {niche_config.entity_frame.main_entity}",
                )
            ],
        ),
        a1_gsc_axes=a1_section,
        a2_catalog=a2_section,
        a3_citation_groups=a3_section,
        a5_pfs=a5_section,
        a6_csm=a6_section,
        a7_vertices=a7_section,
        a9_predicate_map=a9_section,
        a10_bold_families=a10_section,
        a11_gap_map=a11_section,
        a12_attribute_map=a12_section,
        a13_question_map=a13_section,
        a16_featured_snippets=a16_section,
        a17_intent_coverage=a17_section,
    )
    return artifact, pivot_warnings


def run_block_a(**kwargs) -> tuple["A.BlockAArtifact", "gates_mod.GateResult"]:
    """Удобная обёртка: собрать артефакт, прогнать гейт A->B, приложить pivot-предупреждения (Шаг 2)."""
    artifact, pivot_warnings = build_block_a_artifact(**kwargs)
    gate_result = gates_mod.gate_a_to_b(artifact)
    if pivot_warnings:
        gate_result = gate_result.model_copy(update={"warnings": [*gate_result.warnings, *pivot_warnings]})
    return artifact, gate_result
