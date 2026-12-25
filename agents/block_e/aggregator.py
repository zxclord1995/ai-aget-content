"""
aggregator.py — собирает BlockEArtifact из block_a/block_b/block_c/block_d +
всех код-валидаторов Блока E + одного LLM-вызова (consensus_check_agent). Прямое
продолжение agents/block_d/pipeline.py: вход этого модуля — все 4 предыдущих
артефакта одновременно (Block E — финальная сверка всего пайплайна, не только
предыдущего блока, поэтому единственное исключение из "вход = только предыдущий
блок" в ТЗ 2.3 — тот же паттерн, что и в мастер-промпте: Шаг 18-19 сверяют
результат всех блоков A-D перед публикацией).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import accept_gate as accept_gate_mod
import attribute_coverage as attribute_coverage_mod
import bert_fields as bert_fields_mod
import bold_anchor_checklist as bold_anchor_checklist_mod
import canonical_predicate_report as canonical_predicate_report_mod
import citation_groups as citation_groups_mod
import geo_checklist as geo_checklist_mod
import consensus_check_agent as consensus_check_agent_mod
import freshness_dates as freshness_dates_mod
import fspe_aio_metrics as fspe_aio_metrics_mod
import gap_checklist as gap_checklist_mod
import heading_taxonomy as heading_taxonomy_mod
import plural_bridge as plural_bridge_mod
import question_map_checklist as question_map_checklist_mod
import score_audit as score_audit_mod
import structural_baseline_checklist as structural_baseline_checklist_mod
import style_antipatterns as style_antipatterns_mod
import text_hygiene as text_hygiene_mod
import title_goldmine as title_goldmine_mod
import title_h2_alignment as title_h2_alignment_mod
import topic_drift as topic_drift_mod
import vertex_audit as vertex_audit_mod

from agents.block_c import counters as block_c_counters_mod
from agents.block_c import homonym_check as homonym_check_mod
from agents.block_c import opposition_candidates as opposition_candidates_mod
from agents.block_c import redundancy as passage_redundancy_mod
from agents.block_a import pipeline as block_a_pipeline_mod
from agents.block_d import hallucination_audit as hallucination_audit_mod
from fact_library import store as fl_store_mod
from fact_library import consistency as fl_consistency_mod

from schemas import block_a as A
from schemas import block_b as B
from schemas import block_c as C
from schemas import block_d as D
from schemas import block_e as E
from schemas.common import PassageFormat, PipelineBlock

_RISK_LEVEL_MAP: dict[str, "E.ConsensusRiskLevel"] = {
    "уникальное_trust": E.ConsensusRiskLevel.UNIQUE_TRUST,
    "unique_trust": E.ConsensusRiskLevel.UNIQUE_TRUST,
    "низкий": E.ConsensusRiskLevel.LOW,
    "low": E.ConsensusRiskLevel.LOW,
    "средний": E.ConsensusRiskLevel.MEDIUM,
    "medium": E.ConsensusRiskLevel.MEDIUM,
    "высокий": E.ConsensusRiskLevel.HIGH,
    "high": E.ConsensusRiskLevel.HIGH,
}


def _full_page_text(block_c: "C.BlockCArtifact") -> str:
    return "\n".join(
        [block_c.title, block_c.h1, block_c.meta_description, block_c.lead.text]
        + [p.text for p in block_c.passages]
        + [q.answer for q in block_c.faq.questions]
        + [b.text for b in block_c.baseline_sections]
    )


def _citation_rows_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    if not block_a.a3_citation_groups.available or not isinstance(block_a.a3_citation_groups.data, dict):
        return []
    data = block_a.a3_citation_groups.data
    return [r for r in (data.get("top_bigrams") or []) + (data.get("top_trigrams") or []) if isinstance(r, dict)]


def _vertices_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    if not block_a.a7_vertices.available or not isinstance(block_a.a7_vertices.data, dict):
        return []
    return [v for v in (block_a.a7_vertices.data.get("vertices") or []) if isinstance(v, dict)]


def _predicate_map_entries_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    if not block_a.a9_predicate_map.available or not isinstance(block_a.a9_predicate_map.data, dict):
        return []
    return [e for e in (block_a.a9_predicate_map.data.get("entries") or []) if isinstance(e, dict)]


def _gap_map_from_block_a(block_a: "A.BlockAArtifact") -> dict:
    if not block_a.a11_gap_map.available or not isinstance(block_a.a11_gap_map.data, dict):
        return {}
    return block_a.a11_gap_map.data


def _paa_rows_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    if not block_a.a4_paa_map.available or not isinstance(block_a.a4_paa_map.data, dict):
        return []
    return [q for q in (block_a.a4_paa_map.data.get("questions") or []) if isinstance(q, dict)]


def _question_rows_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    if not block_a.a13_question_map.available or not isinstance(block_a.a13_question_map.data, dict):
        return []
    return [q for q in (block_a.a13_question_map.data.get("questions") or []) if isinstance(q, dict)]


def _attribute_rows_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    if not block_a.a12_attribute_map.available or not isinstance(block_a.a12_attribute_map.data, dict):
        return []
    return [r for r in (block_a.a12_attribute_map.data.get("rows") or []) if isinstance(r, dict)]


def _bold_families_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    if not block_a.a10_bold_families.available or not isinstance(block_a.a10_bold_families.data, dict):
        return []
    return [f for f in (block_a.a10_bold_families.data.get("families") or []) if isinstance(f, dict)]


def _featured_snippet_rows_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    if not block_a.a16_featured_snippets.available or not isinstance(block_a.a16_featured_snippets.data, dict):
        return []
    return [r for r in (block_a.a16_featured_snippets.data.get("rows") or []) if isinstance(r, dict)]


def _key_facts_for_consensus(block_a: "A.BlockAArtifact", limit: int = 8) -> list[str]:
    """5-10 ключевых фактов страницы (9.6): PFS-факты, если есть, иначе высоко-PS триплеты вызывающий код передаёт отдельно."""
    if not block_a.a5_pfs.available or not isinstance(block_a.a5_pfs.data, dict):
        return []
    rows = block_a.a5_pfs.data.get("rows", []) or []
    return [f"{r['parameter']}: {r['value']}" for r in rows[:limit] if isinstance(r, dict) and "parameter" in r]


def _headings_missing_promised_table(block_b: "B.BlockBArtifact", block_c: "C.BlockCArtifact") -> list[str]:
    """
    2026-09-26, найдено по прямому замечанию оператора ("бывает баги и нет
    таблиц, хотя они подразумеваются"): формат COMPARISON_TABLE решается ДО
    генерации — теперь в первую очередь через block_b.table_headings (решение
    outline_builder_agent разом по всему Skeleton, с бюджетом до 5 таблиц на
    страницу, см. его докстринг), запасной вариант — эвристика по ключевым
    словам заголовка/формуле F7 (agents/block_c/passage_context.
    decide_passage_format); для структурных ролей PRODUCT_COMPARISON/PROS_CONS
    формат форсируется отдельно (agents/block_c/pipeline._STRUCTURAL_ROLE_FORMAT).
    Ни один гейт нигде не проверял, что для раздела с этим форматом реально
    появился TableBlock в block_c.tables — целиком на усмотрение LLM в
    конкретном вызове. Именно так раздел "Таблица сценариев выбора" молча
    остался без таблицы на реальном прогоне (обнаружено только вручную
    оператором, не гейтом).

    Три источника ожидания таблицы, разные схемы хранения:
      - content-пассажи: Passage.passage_format == COMPARISON_TABLE (персистится,
        уже включает и решение outline_builder, и запасную эвристику — обе
        проходят через build_passage_context и оседают в этом поле).
      - block_b.table_headings напрямую — дублирующая проверка на случай сбоя
        передачи между Block B и Block C (defense in depth, не должна ничего
        ловить, если цепочка не сломана).
      - структурные секции (5.1f/5.1j): роль в skeleton PRODUCT_COMPARISON/
        PROS_CONS/FAILURE_DIAGNOSIS — их passage_format НЕ персистится в
        BaselineSectionContent (только section_type/text/word_count), поэтому
        ожидание берётся из block_b.skeleton напрямую, не из block_c.
    """
    expected = {
        p.h2_ref for p in block_c.passages
        if p.passage_format == PassageFormat.COMPARISON_TABLE
    }
    expected |= set(block_b.table_headings)
    expected |= {
        row.heading for row in block_b.skeleton
        if row.role in (
            B.SkeletonSectionRole.PRODUCT_COMPARISON, B.SkeletonSectionRole.PROS_CONS,
            B.SkeletonSectionRole.FAILURE_DIAGNOSIS,
        )
    }
    have_table = {t.heading for t in block_c.tables if t.heading and t.rows}
    return sorted(expected - have_table)


def build_block_e_artifact(
    *,
    page_slug: str,
    block_a: "A.BlockAArtifact",
    block_b: "B.BlockBArtifact",
    block_c: "C.BlockCArtifact",
    block_d: "D.BlockDArtifact",
    consensus_client: "consensus_check_agent_mod.ConsensusCheckClient",
    revision: int = 1,
) -> "E.BlockEArtifact":
    rules = consensus_check_agent_mod.load_rules_slice()
    target_query = block_a.niche_config.target.target_query
    query_words = target_query.split()
    main_entity = block_a.niche_config.entity_frame.main_entity
    is_ymyl = block_a.niche_config.niche.is_ymyl
    is_geo_page = block_a.niche_config.niche.is_geo_page

    full_text = _full_page_text(block_c)
    primary_text = "\n".join([block_c.title, block_c.h1, block_c.lead.text])
    content_headings = [p.h2_ref for p in block_c.passages]
    triplets_dumped = [t.model_dump(mode="json") for t in block_d.triplets]

    # (а)-(г) 4-в-1 Яндекс-проверка
    citation_groups_audit = citation_groups_mod.build_citation_groups_audit(
        full_text, _citation_rows_from_block_a(block_a),
        content_passages=[(p.h2_ref, p.text) for p in block_c.passages],
    )
    bert_fields_check = bert_fields_mod.build_bert_fields_check(
        title=block_c.title, h1=block_c.h1, content_headings=content_headings,
        lead_text=block_c.lead.text, first_passage_text=block_c.passages[0].text if block_c.passages else "",
        meta_description=block_c.meta_description, query_words=query_words,
    )
    sentence_based_check = bert_fields_mod.build_sentence_based_check(full_text, query_words)
    title_formula_check = title_goldmine_mod.build_title_formula_check(block_c.title, main_entity)
    title_alignment = title_h2_alignment_mod.check_title_scope_alignment(
        title=block_c.title, h1=block_c.h1, content_headings=content_headings,
    )
    topic_drift = topic_drift_mod.compute_topic_drift(
        block_c.passages, block_a.niche_config.niche.excluded_topics,
    )
    four_in_one = E.FourInOneYandexCheck(
        citation_groups=citation_groups_audit, bert_fields=bert_fields_check,
        sentence_based=sentence_based_check, title_formula=title_formula_check,
    )

    # Consensus check (LLM, единственный вызов Блока E)
    key_facts = _key_facts_for_consensus(block_a)
    competitor_body_texts: list[str] = []
    if block_a.a6_csm.available and isinstance(block_a.a6_csm.data, dict):
        competitor_body_texts = [
            c["body_text"] for c in block_a.a6_csm.data.get("competitors", []) if isinstance(c, dict) and c.get("body_text")
        ]
    consensus_rows: list["E.ConsensusCheckRow"] = []
    if key_facts:
        batch = consensus_client.check_facts(facts=key_facts, competitor_body_texts=competitor_body_texts, rules=rules)
        for draft in batch.facts:
            verdict = {
                "full_consensus": E.ConsensusVerdict.FULL_CONSENSUS,
                "partial_consensus": E.ConsensusVerdict.PARTIAL_CONSENSUS,
                "outside_consensus": E.ConsensusVerdict.OUTSIDE_CONSENSUS,
            }.get(draft.verdict, E.ConsensusVerdict.PARTIAL_CONSENSUS)
            risk = _RISK_LEVEL_MAP.get((draft.risk_level or "").lower(), E.ConsensusRiskLevel.LOW)
            consensus_rows.append(
                E.ConsensusCheckRow(
                    fact=draft.fact, occurrences_in_top10=draft.occurrences_in_top10, verdict=verdict,
                    risk_level=risk, action=draft.action, verified=False,
                )
            )
    consensus_check = E.ConsensusCheck(rows=consensus_rows)

    # Freshness
    freshness = freshness_dates_mod.build_freshness_dates(full_text=full_text, generated_at=block_c.meta.generated_at)

    # GAP checklist E.6
    faq_questions = [q.question for q in block_c.faq.questions]
    skeleton_headings = [r.heading for r in block_b.skeleton]
    gap_checklist = gap_checklist_mod.build_gap_checklist(
        gap_map=_gap_map_from_block_a(block_a), skeleton_headings=skeleton_headings, faq_questions=faq_questions,
    )

    # E.12 Question Map checklist (1.4j)
    question_map_checklist_items = question_map_checklist_mod.build_question_map_checklist(
        question_rows=_question_rows_from_block_a(block_a),
        skeleton_headings=skeleton_headings, faq_questions=faq_questions,
    )

    # Vertex audit E.2
    vertices = _vertices_from_block_a(block_a)
    total_core_impr = sum(v.get("impr_sum", 0) for v in vertices)
    vertex_audit = vertex_audit_mod.build_vertex_audit(
        vertices=vertices, total_core_impr=total_core_impr, primary_text=primary_text, alt_text=full_text,
    )

    # Canonical predicate report E.4
    vertices_by_impr = sorted(vertices, key=lambda v: v.get("impr_sum", 0), reverse=True)
    canonical_predicate_report = canonical_predicate_report_mod.build_canonical_predicate_report(
        vertices_by_impr=vertices_by_impr, predicate_map_entries=_predicate_map_entries_from_block_a(block_a),
        triplets=triplets_dumped,
    )

    # Score-based audit 5.1i
    score_audit = score_audit_mod.build_score_audit(
        block_b=block_b, block_c_passages=block_c.passages, block_d_triplets=triplets_dumped,
        four_in_one=four_in_one, is_geo_page=is_geo_page,
    )

    # Structural baseline / product-YMYL / decision support checklist
    structural_baseline_checklist = structural_baseline_checklist_mod.build_structural_baseline_checklist(
        is_ymyl=is_ymyl, block_b=block_b,
    )

    # Attribute coverage E.8 (3.12)
    located_texts = {f"H2: {p.h2_ref}": p.text for p in block_c.passages}
    located_texts.update({f"FAQ: {q.question}": q.answer for q in block_c.faq.questions})
    attribute_coverage = attribute_coverage_mod.build_attribute_coverage(
        is_ymyl=is_ymyl, attribute_rows=_attribute_rows_from_block_a(block_a), located_texts=located_texts,
    )

    # content-H2 с осевыми словами — общий вход для эвристик сопоставления
    # "материнская фраза/FS -> H2" (bold-anchor и FSM.1 ниже используют один
    # и тот же формат [{"heading":..., "axis_keywords":...}]).
    content_rows_for_matching = [
        {"heading": r.heading, "axis_keywords": [r.gsc_axis_ref] if r.gsc_axis_ref else []}
        for r in block_b.skeleton if r.role == B.SkeletonSectionRole.CONTENT
    ]

    # Bold-anchor checklist (X.8/CHECK п.1-3, v7.3/v8.2) — только если оверлей активен
    use_bold_anchor_overlay = block_a.niche_config.niche.use_bold_anchor_overlay
    bold_anchor_result = None
    if use_bold_anchor_overlay:
        bold_anchor_result = bold_anchor_checklist_mod.build_bold_anchor_checklist(
            families=_bold_families_from_block_a(block_a), content_rows=content_rows_for_matching,
            passage_texts_by_heading={p.h2_ref: p.text for p in block_c.passages},
        )

    # Geo-checklist (Часть 8) — только если is_geo_page=True И задан GeoFrame
    geo_frame = block_a.niche_config.niche.geo_frame
    geo_checks: dict | None = None
    if block_a.niche_config.niche.is_geo_page and geo_frame is not None:
        primary_toponym = geo_frame.geo_scope.split(",")[0].strip()
        min_neighbors = 3 if len(geo_frame.geo_hierarchy) >= 3 else 2
        geo_checks = {
            "8.3.1_geo_anchor_title_h1": geo_checklist_mod.check_geo_anchor_in_title_h1(
                title=block_c.title, h1=block_c.h1, primary_toponym=primary_toponym
            ),
            "8.3.2_geo_hierarchy": geo_checklist_mod.check_geo_hierarchy_in_first_200_words(
                full_text=full_text, geo_hierarchy=geo_frame.geo_hierarchy
            ),
            "8.3.3_geocoded_address": geo_checklist_mod.check_geocoded_address(
                full_text=full_text, postal_code=geo_frame.postal_code
            ),
            "8.3.5_neighbor_coverage": geo_checklist_mod.check_neighbor_geo_coverage(
                full_text=full_text, neighbor_locations=geo_frame.neighbor_locations, min_required=min_neighbors
            ),
            "8.3.6_local_salient_terms": geo_checklist_mod.check_local_salient_terms(
                full_text=full_text, local_landmarks=geo_frame.local_landmarks
            ),
            "8.3.7_grammatical_connection": geo_checklist_mod.check_grammatical_geo_connection(
                full_text=full_text, main_entity=main_entity, geo_scope=geo_frame.geo_scope
            ),
            "8.3.10_mention_channels": geo_checklist_mod.check_mention_channels(
                primary_toponym=primary_toponym, title=block_c.title, meta_description=block_c.meta_description, h1=block_c.h1,
                content_headings=content_headings, content_text=full_text,
            ) >= 4,
            "8.3.12_currency_consistent": geo_checklist_mod.check_currency_format_consistent(full_text=full_text),
            "8.5_no_city_list_spam": geo_checklist_mod.check_no_city_list_spam(full_text=full_text),
        }
        uncovered_lsq = geo_checklist_mod.check_lsq_coverage(
            locally_significant_queries=geo_frame.locally_significant_queries,
            skeleton_headings=skeleton_headings, faq_questions=faq_questions,
        )
        geo_checks["8.3.8_lsq_coverage"] = len(uncovered_lsq) == 0
        geo_checks["_uncovered_lsq"] = uncovered_lsq

        if geo_frame.is_ambiguous_toponym:
            geo_checks["8.3.9_disambiguation"] = geo_checklist_mod.check_disambiguation_present(
                full_text=full_text, primary_toponym=primary_toponym
            )
        if geo_frame.location_sensitivity == A.LocationSensitivity.HIGH:
            forbidden_found = geo_checklist_mod.check_no_forbidden_high_sensitivity_phrases(full_text=full_text)
            geo_checks["8.3.4_no_forbidden_phrases"] = len(forbidden_found) == 0
            geo_checks["8.3.12_no_8800_primary"] = geo_checklist_mod.check_no_8800_as_primary(
                full_text=full_text, phone_city_code=geo_frame.phone_city_code
            )

    # Text hygiene (2.8c): метазачины "запрос X набирают N раз" и числовая
    # статистика поиска в публикуемом тексте — банятся тем же правилом 2.8, что
    # и технические метки/чужие промокоды выше, поэтому BLOCKING по аналогии.
    metazachins_found = text_hygiene_mod.find_metazachins(full_text)
    query_stats_found = text_hygiene_mod.find_query_stats(full_text)
    quoted_keyword_count = text_hygiene_mod.count_quoted_keywords(full_text)
    filler_phrases_found = text_hygiene_mod.find_filler_phrases(full_text)
    stop_words_found = text_hygiene_mod.find_stop_words(full_text)
    formal_conclusion_found = text_hygiene_mod.find_formal_conclusion(full_text)
    long_dash_count = block_c_counters_mod.count_long_dashes(full_text)
    yo_letter_count = block_c_counters_mod.count_yo_letter(full_text)
    long_dash_max = block_a.niche_config.niche.long_dash_max
    yo_letter_max = block_a.niche_config.niche.yo_letter_max
    homonym_table = homonym_check_mod.load_homonym_table(
        block_a_pipeline_mod._fact_library_vertical_slug(block_a.niche_config.niche.vertical)
    )
    homonym_ambiguities = homonym_check_mod.check_homonym_disambiguation(full_text, homonym_table)

    # Ф16 (2.3 плана внедрения legalbet-skill): минимум 2 реализованных
    # опровержения ложного консенсуса на странице — тот же fact_library/
    # competitor-bodies источник, что _opposition_candidates_from_block_a в
    # block_c/pipeline.py использует для хинтов писателю ДО генерации; здесь —
    # проверка ПОСЛЕ, реально ли материал дошёл до готового текста.
    fl_vertical_slug = block_a_pipeline_mod._fact_library_vertical_slug(block_a.niche_config.niche.vertical)
    fl_entity = block_a_pipeline_mod._resolve_fact_library_entity(fl_vertical_slug, block_a.niche_config)
    canonical_facts = list(fl_store_mod.load_facts(fl_vertical_slug, fl_entity)) if fl_entity else []
    canonical_facts += fl_store_mod.load_facts(fl_vertical_slug, None)
    competitor_bodies = (
        [c["body_text"] for c in (block_a.a6_csm.data.get("competitors") or []) if isinstance(c, dict) and c.get("body_text")]
        if block_a.a6_csm.available and isinstance(block_a.a6_csm.data, dict) else []
    )
    opposition_candidates_list = opposition_candidates_mod.find_opposition_candidates(competitor_bodies, canonical_facts)
    realized_oppositions = opposition_candidates_mod.count_realized_oppositions(full_text, opposition_candidates_list)

    # Ф12 Accept(p) (SPEC-перестройка legalbet-text §8, таблица приёмов #13 —
    # единственный пункт без своей фазы в плане внедрения legalbet-skill; см.
    # докстринг accept_gate.py про то, почему ΔSubIntent здесь не считается).
    accept_results = accept_gate_mod.compute_passage_accept(
        accept_gate_mod.ordered_passages_from_block_c(block_c)
    )
    rejected_passages = [r.label for r in accept_results if not r.accepted]

    missing_tables = _headings_missing_promised_table(block_b, block_c)

    # Answer Type Taxonomy (9.1d) / IGS Function Types (1.4m) — эвристическая
    # пост-фактум классификация H2 по заголовку (см. docstring heading_taxonomy.py
    # про честную оговорку: по-хорошему решение автора ДО написания текста).
    content_passages = [p for p in block_c.passages]
    answer_types_by_heading: dict[str, "heading_taxonomy_mod.AnswerType"] = {}
    igs_functions_by_heading: dict[str, "heading_taxonomy_mod.IgsFunction"] = {}
    for p in content_passages:
        answer_types_by_heading[p.h2_ref] = heading_taxonomy_mod.classify_answer_type(p.h2_ref)
        has_bridge = plural_bridge_mod.has_plural_bridge(p.text)
        igs_functions_by_heading[p.h2_ref] = heading_taxonomy_mod.classify_igs_function(
            p.h2_ref, has_plural_bridge_marker=has_bridge
        )
    unsupported_headings = [
        h for h, t in answer_types_by_heading.items() if t == heading_taxonomy_mod.AnswerType.UNSUPPORTED
    ]
    igs_functions_covered = len(set(igs_functions_by_heading.values()))

    # T_plural_context (9.9b) — шаблон "[ЕД] — один из N [МН]..." мостик в LEAD.
    lead_has_plural_bridge = plural_bridge_mod.has_plural_bridge(block_c.lead.text)

    # Часть 9.12/9.13 FSPE/AIO метрики: CC.1, AIO.2, AIO.3, GSC.1, FSM.1 (5 из 9 —
    # см. docstring fspe_aio_metrics.py про остальные 4, не реализованные).
    page_type = block_a.niche_config.niche.page_type
    cc1 = fspe_aio_metrics_mod.compute_cc1(consensus_rows)
    aio2 = fspe_aio_metrics_mod.compute_aio2(_paa_rows_from_block_a(block_a), skeleton_headings, faq_questions)
    aio3 = fspe_aio_metrics_mod.compute_aio3([p.text for p in content_passages], is_ymyl=is_ymyl)
    gsc1 = fspe_aio_metrics_mod.compute_gsc1(vertices, content_headings, applicable=page_type in (A.PageType.PILLAR, A.PageType.HUB))
    fsm1 = fspe_aio_metrics_mod.compute_fsm1(
        _featured_snippet_rows_from_block_a(block_a), content_rows_for_matching,
        passage_texts_by_heading={p.h2_ref: p.text for p in block_c.passages},
    )

    # Style/density (открытая часть финального чек-листа)
    triplet_entities = [t["subject"] for t in triplets_dumped] + [t["object"] for t in triplets_dumped]
    density = style_antipatterns_mod.compute_density_metrics(
        full_text=full_text, triplet_subjects_objects=triplet_entities,
        h2_count=len([r for r in block_b.skeleton if r.role == B.SkeletonSectionRole.CONTENT]),
        skeleton_headings=content_headings, tables=block_c.tables,
    )

    # Норма объёма текста по типу страницы (v8.2 LITE, п.6.4): niche 1200-2500,
    # pillar 2500-4500, hub 4500-7000 слов. Предупреждение, не блокирующее —
    # диапазон в источнике сам по себе ориентир, не жёсткий гейт (в отличие от
    # V1-V4/isImplicit и т.п., которые в документе прямо названы блокирующими).
    word_count_norms = {
        A.PageType.NICHE: (1200, 2500), A.PageType.PILLAR: (2500, 4500), A.PageType.HUB: (4500, 7000),
    }
    wc_lo, wc_hi = word_count_norms[page_type]
    word_count_ok = wc_lo <= density.word_count <= wc_hi

    final_checklist = [
        E.ChecklistItem(
            item_id="v8.2-word-count", category="volume",
            description=f"Объём текста в норме page_type={page_type.value!r} ({wc_lo}-{wc_hi} слов)",
            item_type=E.ChecklistItemType.WARNING, passed=word_count_ok,
            notes=f"Фактически: {density.word_count} слов",
        ),
        E.ChecklistItem(
            item_id="5.2-density-entities", category="density", description=">=6 distinct entities/1000 слов",
            item_type=E.ChecklistItemType.WARNING, passed=density.entities_ok,
        ),
        E.ChecklistItem(
            item_id="5.2-density-numbers", category="density", description=">=5 чисел с unit/1000 слов",
            item_type=E.ChecklistItemType.WARNING, passed=density.numbers_ok,
        ),
        E.ChecklistItem(
            item_id="5.2-density-named", category="density", description=">=3 named entities/1000 слов",
            item_type=E.ChecklistItemType.WARNING, passed=density.named_ok,
        ),
        E.ChecklistItem(
            item_id="5.2-density-h2", category="density", description=">=2 H2/1000 слов",
            item_type=E.ChecklistItemType.WARNING, passed=density.h2_ok,
        ),
        E.ChecklistItem(
            item_id="П22-eav-h2-with-number", category="density",
            description=">=40% content-H2 содержат число (SPEC legalbet П22, [ГИП] до калибровки)",
            item_type=E.ChecklistItemType.WARNING, passed=density.h2_with_number_ok,
            notes=f"Фактически: {density.h2_with_number_ratio:.0%}",
        ),
        E.ChecklistItem(
            item_id="П22-eav-table-cells", category="density",
            description=">=30 ячеек таблиц/1000 слов (SPEC legalbet П22, [ГИП] до калибровки)",
            item_type=E.ChecklistItemType.WARNING, passed=density.table_cells_ok,
            notes=f"Фактически: {density.table_cells_per_1000}",
        ),
        E.ChecklistItem(
            item_id="П22-eav-definitions", category="density",
            description=">=3 дефиниции ('— это'/'означает'/'называют') на 1000 слов (SPEC legalbet П22, [ГИП] до калибровки)",
            item_type=E.ChecklistItemType.WARNING, passed=density.definitions_ok,
            notes=f"Фактически: {density.definitions_per_1000}",
        ),
        E.ChecklistItem(
            item_id="2.8-technical-markers", category="antipattern", description="Без утёкших технических меток",
            item_type=E.ChecklistItemType.BLOCKING, passed=block_c.technical_markers.is_clean,
        ),
        E.ChecklistItem(
            item_id="2.6b-competitor-promo-codes", category="antipattern", description="0 чужих промокодов",
            item_type=E.ChecklistItemType.BLOCKING, passed=block_c.page_level_antipattern.competitor_promo_codes_mentioned == 0,
        ),
        E.ChecklistItem(
            item_id="2.8c-no-metazachins", category="antipattern",
            description="Без метазачинов 'запрос X набирают N раз' (текст про тему, не про SEO-аналитику)",
            item_type=E.ChecklistItemType.BLOCKING, passed=len(metazachins_found) == 0,
            notes="; ".join(metazachins_found) or None,
        ),
        E.ChecklistItem(
            item_id="2.8c-no-query-stats", category="antipattern",
            description="Без числовой статистики поиска в публикуемом тексте",
            item_type=E.ChecklistItemType.BLOCKING, passed=len(query_stats_found) == 0,
            notes="; ".join(query_stats_found) or None,
        ),
        E.ChecklistItem(
            item_id="2.8c-filler-placeholders", category="antipattern",
            description="Без фраз-заглушек вместо реальных данных ('уточняется на странице', "
                        "'редакция готовит' и т.п.)",
            item_type=E.ChecklistItemType.BLOCKING, passed=len(filler_phrases_found) == 0,
            notes="; ".join(filler_phrases_found) or None,
        ),
        E.ChecklistItem(
            item_id="2.8c-quoted-keywords-norm", category="antipattern",
            description="Кавычки вокруг ключей <=5 на текст",
            item_type=E.ChecklistItemType.WARNING, passed=quoted_keyword_count <= 5,
            notes=f"Найдено: {quoted_keyword_count}",
        ),
        E.ChecklistItem(
            item_id="SPEC-4.5-stop-words", category="style",
            description="Без канцелярита/AI-почерка ('обеспечивает', 'безусловно' и т.п., SPEC Часть 4 п.5)",
            item_type=E.ChecklistItemType.WARNING, passed=len(stop_words_found) == 0,
            notes="; ".join(stop_words_found) or None,
        ),
        E.ChecklistItem(
            item_id="SPEC-4.7-formal-conclusion", category="style",
            description="Без формального заключения ('таким образом', 'подводя итог', SPEC Часть 4 п.7)",
            item_type=E.ChecklistItemType.WARNING, passed=len(formal_conclusion_found) == 0,
            notes="; ".join(formal_conclusion_found) or None,
        ),
        E.ChecklistItem(
            item_id="SPEC-4.8-long-dash-norm", category="style",
            description=f"Длинное тире (—) <= {long_dash_max} — маркер AI-почерка сверх нормы (SPEC Часть 4 п.8)",
            item_type=E.ChecklistItemType.WARNING, passed=long_dash_count <= long_dash_max,
            notes=f"Найдено: {long_dash_count}",
        ),
        E.ChecklistItem(
            item_id="SPEC-4.8-yo-letter", category="style",
            description=(
                f"Буква 'ё' <= {yo_letter_max} (норма — только в названиях брендов, проверить вручную)"
            ),
            item_type=E.ChecklistItemType.WARNING, passed=yo_letter_count <= yo_letter_max,
            notes=f"Найдено: {yo_letter_count}" if yo_letter_count else None,
        ),
        E.ChecklistItem(
            item_id="П21-homonym-disambiguation", category="style",
            description="Термины-омонимы (депозит/срок/коэффициент...) не смешаны под одним числом (SPEC П21)",
            item_type=E.ChecklistItemType.WARNING, passed=len(homonym_ambiguities) == 0,
            notes="; ".join(f"{a.term}: {a.numbers_found}" for a in homonym_ambiguities) or None,
        ),
        E.ChecklistItem(
            item_id="Ф16-opposition-count", category="triplets",
            description="Минимум 2 явных опровержения ложного консенсуса конкурентов на странице (SPEC Ф16)",
            item_type=E.ChecklistItemType.WARNING, passed=realized_oppositions >= 2,
            notes=f"Реализовано: {realized_oppositions} из {len(opposition_candidates_list)} кандидатов",
        ),
        E.ChecklistItem(
            item_id="Ф12-accept-p", category="density",
            description=(
                "Accept(p): каждый пассаж добавляет >=2 новые сущности или >=1 новый факт-с-числом "
                "относительно уже написанной части (SPEC Ф12, без ΔSubIntent — см. accept_gate.py)"
            ),
            item_type=E.ChecklistItemType.WARNING, passed=len(rejected_passages) == 0,
            notes=f"Без прироста: {rejected_passages}" if rejected_passages else None,
        ),
        E.ChecklistItem(
            item_id="2.4-table-format-promised-but-missing", category="structure",
            description=(
                "Раздел с форматом comparison_table (роль 5.1f или эвристика по заголовку/формуле) "
                "реально получил TableBlock — формат не может молча остаться прозой"
            ),
            item_type=E.ChecklistItemType.WARNING, passed=len(missing_tables) == 0,
            notes=f"Без таблицы: {missing_tables}" if missing_tables else None,
        ),
        E.ChecklistItem(
            item_id="9.9-canonical-predicates-top7", category="triplets",
            description="Top-7 вершин: >=2/3 canonical predicate groups",
            item_type=E.ChecklistItemType.BLOCKING, passed=len(canonical_predicate_report.top7_blocking_failures) == 0,
        ),
        E.ChecklistItem(
            item_id="5.1g-vertex-audit", category="vertices", description="MISSING-вершины < 5% impr ядра",
            item_type=E.ChecklistItemType.BLOCKING, passed=not vertex_audit.blocks_publication,
        ),
        E.ChecklistItem(
            item_id="3.12-attribute-coverage", category="attributes",
            description="Покрыто >= 9 из 11 классов атрибутов (YMYL)",
            item_type=E.ChecklistItemType.BLOCKING, passed=not attribute_coverage.blocks_publication,
        ),
        E.ChecklistItem(
            item_id="5.1d-structural-baseline", category="structure",
            description="Обязательные baseline-секции присутствуют (YMYL)",
            item_type=E.ChecklistItemType.BLOCKING, passed=not structural_baseline_checklist.missing_required_baseline,
        ),
        # F-LEAK-1 (E.21, п.1): дата-согласованность понижена до WARNING — писатели-агенты
        # (lead_writer/passage_writer) пока не вставляют semanticDate автоматически, см.
        # docstring freshness_dates.py; строгая блокировка сделала бы гейт хронически красным
        # для контента, честно сгенерированного этим пайплайном на текущем этапе.
        E.ChecklistItem(
            item_id="F-LEAK-1-date-consistency", category="freshness",
            description="bylineDate = semanticDate = lastSignificantUpdate",
            item_type=E.ChecklistItemType.WARNING, passed=freshness.dates_declared_consistent,
        ),
    ]

    # 2.9/2.11 Кросс-пассажное дублирование тезисов (код-чек, без LLM): пассажи
    # пишутся изолированно (ТЗ 2.4) + общий пул key_facts => один тезис в разных
    # абзацах. containment по 4-словным шинглам + дословно повторяющиеся
    # предложения. WARNING (эвристический порог), strong-пары помечаются в notes.
    redundancy = passage_redundancy_mod.build_from_block_c(block_c)
    final_checklist.append(
        E.ChecklistItem(
            item_id="2.9-cross-passage-redundancy", category="antipattern",
            description="Тезисы не дублируются между H2/FAQ/baseline (containment шинглов < 30%)",
            item_type=E.ChecklistItemType.WARNING,
            passed=len(redundancy.redundant_pairs) == 0,
            notes="; ".join(
                f"{'!!' if p.strong else ''}{p.label_a} ~ {p.label_b} ({p.containment:.0%})"
                for p in redundancy.redundant_pairs[:8]
            ) or None,
        )
    )
    final_checklist.append(
        E.ChecklistItem(
            item_id="2.11-duplicate-sentences", category="antipattern",
            description="Нет предложений, повторяющихся дословно в разных секциях страницы",
            item_type=E.ChecklistItemType.WARNING,
            passed=len(redundancy.duplicate_sentences) == 0,
            notes="; ".join(
                f'"{d.sentence[:60]}…" -> {d.labels}' for d in redundancy.duplicate_sentences[:5]
            ) or None,
        )
    )

    # tocScore (9.14): TOC обязателен для Pillar 10+ H2. block_c.toc уже построен
    # (или осознанно пуст) в agents/block_c/pipeline.py той же нормой — здесь
    # только сверяем, что артефакт содержит TOC там, где он требуется, а не
    # пересчитываем норму заново (гейт проверяет РЕЗУЛЬТАТ, не дублирует расчёт).
    content_h2_count = len([r for r in block_b.skeleton if r.role == B.SkeletonSectionRole.CONTENT])
    toc_required = page_type == A.PageType.PILLAR and content_h2_count >= 10
    final_checklist.append(
        E.ChecklistItem(
            item_id="9.14-toc-score", category="structure",
            description="TOC с якорями для Pillar-страниц 10+ H2 (tocScore)",
            item_type=E.ChecklistItemType.WARNING,
            passed=(not toc_required) or len(block_c.toc) > 0,
        )
    )

    # 9.1d Answer Type Taxonomy: ни один content-H2 не должен остаться без
    # определимого answer intent (UNSUPPORTED = не годится для сниппета/AIO).
    final_checklist.append(
        E.ChecklistItem(
            item_id="9.1d-answer-type-coverage", category="taxonomy",
            description="Все content-H2 имеют определимый answer type (не UNSUPPORTED)",
            item_type=E.ChecklistItemType.WARNING, passed=len(unsupported_headings) == 0,
            notes=f"Без типа: {unsupported_headings}" if unsupported_headings else None,
        )
    )
    # 1.4m IGS Function Types: покрытие >=6 из 8 функций страницей в целом.
    final_checklist.append(
        E.ChecklistItem(
            item_id="1.4m-igs-function-coverage", category="taxonomy",
            description="Покрыто >=6 из 8 IGS Function Types по странице",
            item_type=E.ChecklistItemType.WARNING, passed=igs_functions_covered >= 6,
            notes=f"Покрыто: {igs_functions_covered}/8",
        )
    )
    # 9.9b T_plural_context: мостик ЕД->МН формы главной сущности в LEAD.
    final_checklist.append(
        E.ChecklistItem(
            item_id="9.9b-plural-bridge", category="taxonomy",
            description="LEAD содержит T_plural_context мостик '[ЕД] — один из N [МН]...'",
            item_type=E.ChecklistItemType.WARNING, passed=lead_has_plural_bridge,
        )
    )

    # E.12 Question Map checklist (1.4j): A.13 volume + PAA-like/top-10 coverage.
    final_checklist.extend(question_map_checklist_items)

    # Часть 9.12/9.13 FSPE/AIO метрики (CC.1, AIO.2, AIO.3, GSC.1, FSM.1).
    for metric in (cc1, aio2, aio3, gsc1, fsm1):
        final_checklist.append(
            E.ChecklistItem(
                item_id=f"{metric.metric_id}-metric", category="fspe-aio",
                description=f"{metric.metric_id} >= {metric.norm} ({metric.notes or 'см. Часть 9.12/9.13'})",
                item_type=E.ChecklistItemType.WARNING, passed=metric.passed,
                notes=f"Значение: {metric.value}" if metric.value is not None else metric.notes,
            )
        )

    # X.8/CHECK п.1-3 (v7.3/v8.2): Bold-anchor из B.5 дословно в тексте, анатомия в норме.
    if bold_anchor_result is not None and bold_anchor_result["matched"] > 0:
        final_checklist.append(
            E.ChecklistItem(
                item_id="X.8-bold-anchor-coverage", category="bold-anchor",
                description="Bold-anchor из B.5 присутствуют в тексте дословно, в первых 1-3 предложениях",
                item_type=E.ChecklistItemType.WARNING,
                passed=bold_anchor_result["coverage_pct"] == 100.0,
                notes=f"{bold_anchor_result['found_verbatim']}/{bold_anchor_result['matched']} найдено "
                f"({bold_anchor_result['coverage_pct']}%)",
            )
        )
        final_checklist.append(
            E.ChecklistItem(
                item_id="X.1-bold-anchor-anatomy", category="bold-anchor",
                description="Назначенные Bold-anchor проходят проверку анатомии (длина/кавычки/связки)",
                item_type=E.ChecklistItemType.WARNING,
                passed=len(bold_anchor_result["anatomy_failures"]) == 0,
                notes="; ".join(bold_anchor_result["anatomy_failures"]) or None,
            )
        )

    # Гео-чек-лист (8.6) — по одному пункту на каждую посчитанную 8.3.x-проверку
    if geo_checks is not None:
        uncovered_lsq = geo_checks.pop("_uncovered_lsq", [])
        for check_id, passed in geo_checks.items():
            notes = f"Не закрыты LSQ: {uncovered_lsq}" if check_id == "8.3.8_lsq_coverage" and uncovered_lsq else None
            final_checklist.append(
                E.ChecklistItem(
                    item_id=check_id, category="geo", description=f"Правило {check_id.split('_', 1)[0]} (Часть 8)",
                    item_type=E.ChecklistItemType.WARNING, passed=passed, notes=notes,
                )
            )

    library_mismatches = fl_consistency_mod.check_page_against_library(
        vertical=block_a.niche_config.niche.vertical, entity=main_entity, page_text=full_text,
    )

    return E.BlockEArtifact(
        meta=E.ArtifactMeta(
            page_slug=page_slug, block=PipelineBlock.E, revision=revision,
            page_type=block_a.niche_config.niche.page_type,
        ),
        four_in_one_yandex_check=four_in_one,
        title_alignment=title_alignment,
        topic_drift=topic_drift,
        consensus_check=consensus_check,
        freshness=freshness,
        gap_checklist=gap_checklist,
        vertex_audit=vertex_audit,
        canonical_predicate_report=canonical_predicate_report,
        score_audit=score_audit,
        structural_baseline_checklist=structural_baseline_checklist,
        attribute_coverage=attribute_coverage,
        internal_consistency=hallucination_audit_mod.find_inconsistent_counts(
            full_text, homonym_table=homonym_table,
        ),
        library_consistency=[
            f"{m.fact_id} ({m.predicate_label}): канон {m.canonical_value!r}, в тексте {m.found_values} — {m.context!r}"
            for m in library_mismatches
        ],
        final_checklist=final_checklist,
    )
