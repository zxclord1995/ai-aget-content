"""
Пайплайн Блока D: block_a.json + block_c.json -> triplet_generator (LLM, 1 вызов
на content-пассаж) -> predicate_validator + hallucination_audit + mention_channels
(код) -> BlockDArtifact -> gate D->E.

Прямое продолжение agents/block_c/pipeline.py: вход этого модуля — BlockCArtifact
(готовые тексты lead/пассажей/FAQ, из которых извлекаются триплеты и по которым
код проверяет Mention Channels) + тот же BlockAArtifact (PFS для Hallucination
Audit, главная сущность для Page Roles).

Дизайн-решения (см. также docstring hallucination_audit.py/mention_channels.py):

  - Status (assertion/supporting), Verified_Source, Mention Channels — ВСЕГДА код,
    никогда не спрашиваются у triplet_generator_agent.py (ТЗ 2.5).
  - isImplicit (3.4, критично для гейта D->E) вычисляется кодом: буквальный поиск
    слов главной сущности в собранном теле страницы (lead+пассажи+FAQ), а не
    константа/догадка модели.
  - isReferencePage — эвристика из самого правила 3.4 ("URL должен матчить главную
    сущность, для серийных карточек — reference для бренда"): True, если
    pivot_decision.needs_own_page=True (уже вычислено в Блоке A).
  - isAuthor/isPublisher остаются False — это site-wide факты (кто автор/владелец
    сайта в KG), не выводимые из данных одной страницы; страница проходит
    Disconnected Entity Check через isReferencePage, когда это применимо, иначе
    гейт честно укажет на нехватку (см. PageRoles.disconnected_entity_check_passed).
  - anchor_triplets остаётся пустым списком: онсайт/оффдомен-перелинковка требует
    графа ссылок сайта, которого пока нет ни в одном артефакте пайплайна A-C —
    явно зафиксированный пробел, не тихая заглушка.
  - path_chains строятся кодом: группировка индексов триплетов по heading_path,
    разбитая на цепочки по 2-5 (правило 3.1: "минимум 5 path-цепочек по 2-5
    триплетов"), а не отдельный LLM-вызов.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import hallucination_audit as hallucination_audit_mod
import kg_lookup as kg_lookup_mod
import mention_channels as mention_channels_mod
import predicate_validator as predicate_validator_mod
import triplet_generator_agent as triplet_generator_agent_mod
from block_c import homonym_check as homonym_check_mod
from block_a import pipeline as block_a_pipeline_mod

from schemas import block_a as A
from schemas import block_c as C
from schemas import block_d as D
from schemas.common import PipelineBlock

from orchestrator import gates as gates_mod

_PATH_CHUNK_SIZE = 5


def _pfs_rows_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    if not block_a.a5_pfs.available or not isinstance(block_a.a5_pfs.data, dict):
        return []
    rows = block_a.a5_pfs.data.get("rows", []) or []
    return [r for r in rows if isinstance(r, dict)]


def _competitor_body_texts_from_block_a(block_a: "A.BlockAArtifact") -> list[str]:
    """Правило 3.11, Verified_Source SERP-3+/SERP-1-2 — см. docstring hallucination_audit.py."""
    if not block_a.a6_csm.available or not isinstance(block_a.a6_csm.data, dict):
        return []
    competitors = block_a.a6_csm.data.get("competitors", []) or []
    return [c["body_text"] for c in competitors if isinstance(c, dict) and c.get("body_text")]


def _entity_appears_in_body(main_entity: str, body_text: str) -> bool:
    words = [w.lower() for w in main_entity.split() if len(w) > 2]
    if not words:
        return False
    body_lower = body_text.lower()
    return all(w in body_lower for w in words)


def _chunk_into_chains(indices: list[int], size: int) -> list[list[int]]:
    chains: list[list[int]] = []
    for i in range(0, len(indices), size):
        chunk = indices[i : i + size]
        if len(chunk) >= 2:
            chains.append(chunk)
        elif chains:
            chains[-1].extend(chunk)  # хвост из 1 триплета — дописать в предыдущую цепочку
    return chains


def build_block_d_artifact(
    *,
    page_slug: str,
    block_a: "A.BlockAArtifact",
    block_c: "C.BlockCArtifact",
    triplet_generator: "triplet_generator_agent_mod.TripletGeneratorClient",
    revision: int = 1,
    extra_pfs_rows: list[dict] | None = None,
    previous_artifact: "D.BlockDArtifact | None" = None,
    retry_scope: list[str] | None = None,
) -> tuple["D.BlockDArtifact", list[str]]:
    # extra_pfs_rows — атомарные факты из fact_library (generator_feed.pfs_rows),
    # форма PfsRow. Verified_Source триплета сверяется с ними наравне с a5_pfs
    # (hallucination_audit.matches_pfs). Пусто по умолчанию — обратная совместимость.
    #
    # previous_artifact/retry_scope (2026-09-17, по прямому запросу оператора —
    # "Block C D сильно жрут лимиты, ретрай — это ПОЛНАЯ пересборка блока, косяк"):
    # раньше гейт D->E, найдя UNVERIFIED-триплеты хотя бы в одном пассаже, откатывал
    # RetryPolicy на Block D целиком — весь build_block_d_artifact вызывался заново,
    # заново генерируя триплеты ДЛЯ ВСЕХ пассажей (batch generate_triplets_batch на
    # каждый), хотя Hallucination Audit (rule 3.11) — код, не LLM, и он уже точно
    # знает, какие ИМЕННО пассажи виноваты (gates.gate_d_to_e теперь кладёт их
    # heading_path в GateResult.retry_scope). Если оба параметра переданы (раннер
    # это делает только при настоящем ретрае того же блока — см.
    # orchestrator/state_machine.py._run_block), пассажи ВНЕ retry_scope не идут
    # на новый LLM-вызов вообще: их триплеты берутся из previous_artifact как есть
    # (verified_source/channels не пересчитываются намеренно — они зависят только от
    # pfs_rows/competitor_body_texts/content_texts, которые между двумя вызовами
    # ЭТОГО блока не меняются, раз block_c не менялся).
    rules = triplet_generator_agent_mod.load_rules_slice()
    main_entity = block_a.niche_config.entity_frame.main_entity
    pfs_rows = _pfs_rows_from_block_a(block_a)
    for r in extra_pfs_rows or []:
        if isinstance(r, dict) and r not in pfs_rows:
            pfs_rows.append(r)
    competitor_body_texts = _competitor_body_texts_from_block_a(block_a)
    is_geo_page = block_a.niche_config.niche.is_geo_page

    warnings: list[str] = []

    content_texts = [block_c.lead.text] + [p.text for p in block_c.passages] + [q.answer for q in block_c.faq.questions]
    content_blob = "\n".join(content_texts)

    # Text-level claims (2026-09-21, "есть странные расхождения в тексте, не только
    # триплеты") — сырой текст КАЖДОГО пассажа (не только 2-4 факта, отобранных
    # triplet_generator'ом), проверенный тем же буквальным substring-механизмом,
    # что и триплеты выше (см. докстрин hallucination_audit.find_text_claims).
    # Дёшево (чистый regex, без LLM) — пересчитывается заново на каждый вызов,
    # без reuse-по-retry_scope оптимизации триплетов (та существует ради дорогого
    # LLM-вызова, здесь его нет).
    text_claims: list["D.TextClaimCheck"] = []
    for passage in [*block_c.passages]:
        for claim in hallucination_audit_mod.find_text_claims(passage.text):
            verified = hallucination_audit_mod.compute_verified_source_for_text(
                claim, pfs_rows=pfs_rows, competitor_body_texts=competitor_body_texts,
            )
            text_claims.append(D.TextClaimCheck(heading_path=passage.h2_ref, claim_text=claim, verified_source=verified))
    for claim in hallucination_audit_mod.find_text_claims(block_c.lead.text):
        verified = hallucination_audit_mod.compute_verified_source_for_text(
            claim, pfs_rows=pfs_rows, competitor_body_texts=competitor_body_texts,
        )
        text_claims.append(D.TextClaimCheck(heading_path="LEAD", claim_text=claim, verified_source=verified))

    # Внутренняя самосогласованность (advisory для ЭТОГО вызова — итог уходит в
    # warnings, не в гейт; см. обновлённый докстринг find_inconsistent_counts про
    # то, что у функции есть и другой, блокирующий вызывающий код в aggregator.py):
    # то же "17 БК" в LEAD, не подтверждённое фактическим перечислением брендов
    # по тексту — расхождение внутри страницы, не с внешним источником.
    homonym_table = homonym_check_mod.load_homonym_table(
        block_a_pipeline_mod._fact_library_vertical_slug(block_a.niche_config.niche.vertical)
    )
    warnings.extend(
        f"Внутреннее расхождение: {w}"
        for w in hallucination_audit_mod.find_inconsistent_counts(content_blob, homonym_table=homonym_table)
    )

    # Переиспользуемые триплеты (см. докстринг previous_artifact/retry_scope выше):
    # пассажи, которых нет в retry_scope, вообще не идут на новый LLM-вызов — их
    # триплеты копируются из предыдущей ревизии как есть.
    reused_by_heading: dict[str, list["D.TripletRow"]] = {}
    if previous_artifact is not None and retry_scope is not None:
        scope_set = set(retry_scope)
        for t in previous_artifact.triplets:
            if t.heading_path not in scope_set:
                reused_by_heading.setdefault(t.heading_path, []).append(t)

    passages_for_llm = [p for p in block_c.passages if p.h2_ref not in reused_by_heading]

    # Батч по несколько пассажей на LLM-вызов, если клиент это умеет (hasattr —
    # generate_triplets_batch опциональна в протоколе, см. её докстринг) — раньше
    # это было 1 вызов НА КАЖДЫЙ content-H2 (14 вызовов на реальном прогоне этой
    # страницы, самая дорогая по числу вызовов часть блока D). Старые клиенты/
    # обёртки без этого метода (напр. _QaRetryingTripletGeneratorClient в
    # scripts/run_end_to_end_legalbet_bookmakers_hub.py) продолжают работать по
    # одному — обратная совместимость, не поведенческое изменение для них.
    if not passages_for_llm:
        batches: list = []
    elif hasattr(triplet_generator, "generate_triplets_batch"):
        batches = triplet_generator.generate_triplets_batch(
            items=[{"heading": p.h2_ref, "passage_text": p.text} for p in passages_for_llm],
            main_entity=main_entity, rules=rules,
        )
    else:
        batches = [
            triplet_generator.generate_triplets(
                heading=p.h2_ref, passage_text=p.text, main_entity=main_entity, rules=rules
            )
            for p in passages_for_llm
        ]
    batches_by_heading = dict(zip((p.h2_ref for p in passages_for_llm), batches))

    triplets: list["D.TripletRow"] = []
    index = 1
    for passage in block_c.passages:
        if passage.h2_ref in reused_by_heading:
            for prev_triplet in reused_by_heading[passage.h2_ref]:
                triplets.append(prev_triplet.model_copy(update={"index": index}))
                index += 1
            continue
        batch = batches_by_heading[passage.h2_ref]
        for draft in batch.triplets:
            normalized_predicate, predicate_valid = predicate_validator_mod.validate_predicate(
                draft.predicate, allow_geo_overlay=is_geo_page
            )
            if not predicate_valid:
                warnings.append(
                    f"№{index} ({passage.h2_ref}): предикат {draft.predicate!r} вне контролируемого "
                    f"словаря 3.6 (нормализовано: {normalized_predicate!r})"
                )

            try:
                triplet_type = D.TripletType(draft.triplet_type)
            except ValueError:
                triplet_type = D.TripletType.PROPERTY
                warnings.append(f"№{index}: неизвестный triplet_type {draft.triplet_type!r}, использован PROPERTY")

            try:
                sentiment = D.SentimentPolarity(draft.sentiment_polarity)
            except ValueError:
                sentiment = D.SentimentPolarity.NEUTRAL

            expected_case = None
            if draft.expected_case:
                try:
                    expected_case = D.RussianCase(draft.expected_case)
                except ValueError:
                    expected_case = None

            status = D.TripletStatus.ASSERTION if draft.ps >= 8 else D.TripletStatus.SUPPORTING
            verified_source = hallucination_audit_mod.compute_verified_source(
                subject=draft.subject, object_=draft.object, triplet_type=triplet_type, pfs_rows=pfs_rows,
                competitor_body_texts=competitor_body_texts,
                provenance_text_span=draft.provenance_text_span,
            )
            channels = mention_channels_mod.compute_mention_channels(
                subject=draft.subject, object_=draft.object,
                title=block_c.title, meta_description=block_c.meta_description, content_texts=content_texts,
            )
            kg_result = kg_lookup_mod.lookup_entity(draft.canonical_entity)

            triplets.append(
                D.TripletRow(
                    index=index, subject=draft.subject, canonical_entity=draft.canonical_entity,
                    mid=kg_result.mid, kg_category=kg_result.kg_category,
                    predicate=normalized_predicate, object=draft.object, triplet_type=triplet_type,
                    ps=draft.ps, entity_confidence=draft.entity_confidence, mention_confidence=draft.mention_confidence,
                    status=status, sentiment_polarity=sentiment, ud_pattern=draft.ud_pattern,
                    expected_case=expected_case, mention_channels=channels, heading_path=passage.h2_ref,
                    best_realization_form=draft.best_realization_form, provenance_text_span=draft.provenance_text_span,
                    verified_source=verified_source, is_compound=draft.is_compound,
                    compound_components=draft.compound_components,
                )
            )
            index += 1

    by_heading: dict[str, list[int]] = {}
    for t in triplets:
        by_heading.setdefault(t.heading_path, []).append(t.index)
    path_chains = [
        D.PathChain(path_id=f"path-{heading}-{i}", triplet_indices=chain, description=heading)
        for heading, idx_list in by_heading.items()
        for i, chain in enumerate(_chunk_into_chains(idx_list, _PATH_CHUNK_SIZE), start=1)
    ]

    page_roles = D.PageRoles(
        entity_ref=main_entity,
        is_author=False,
        is_publisher=False,
        is_reference_page=block_a.pivot_decision.needs_own_page,
        is_implicit=not _entity_appears_in_body(main_entity, content_blob),
    )

    artifact = D.BlockDArtifact(
        meta=D.ArtifactMeta(
            page_slug=page_slug, block=PipelineBlock.D, revision=revision,
            page_type=block_a.niche_config.niche.page_type,
        ),
        triplets=triplets, page_roles=page_roles, path_chains=path_chains, anchor_triplets=[],
        text_claims=text_claims,
    )
    return artifact, warnings


def run_block_d(**kwargs) -> tuple["D.BlockDArtifact", "gates_mod.GateResult"]:
    """Удобная обёртка: собрать артефакт, прогнать гейт D->E, приложить warnings валидатора предикатов."""
    artifact, warnings = build_block_d_artifact(**kwargs)
    gate_result = gates_mod.gate_d_to_e(artifact)
    if warnings:
        gate_result = gate_result.model_copy(update={"warnings": [*gate_result.warnings, *warnings]})
    return artifact, gate_result
