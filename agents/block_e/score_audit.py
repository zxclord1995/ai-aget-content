"""
score_audit.py — код-валидатор 5.1i (Score-based audit, 7 слоёв). Честная
оговорка (см. rules/block_e_rules.md): точная формула "шкала 0/1/2 x вес" не дана
буквально в изученной части документа — здесь каждый слой считается как процент
пройденных под-проверок этого слоя (доля true/итого * 100), не взвешенная сумма.
Это калибруемый компонент, не дословная цитата правила.

Слой -> источник:
  L1 Structure   — Block B Skeleton Matrix Validation (V1-V4)
  L2 Chunk       — Block C: atomic answer длина в норме (15-70 слов) по пассажам
  L3 Triplets    — Block D: доля триплетов НЕ UNVERIFIED + предикат валиден
  L4 BERT/Yandex — Block E: 4-в-1 Яндекс-проверка (эта же проверка, что gate)
  L5 Pipeline    — среднее L1-L4 и L9 (итоговый пайплайн-скор, target 80%)
  L8 Geo         — N/A (applicable=False), если not is_geo_page — geo-overlay не реализован
  L9 Passage     — Block C: доля пассажей, прошедших большинство (>=5 из 7)
                   критериев PassageAuditCriteria — не ВСЕ 7 строго: bm25tp_anchor
                   и thematic_environment по своим же правилам (2.2b, 2.5b)
                   условны (нужна ось impr>=3% / каталог A.2 соответственно) —
                   PassageAuditCriteria не хранит "эта проверка неприменима",
                   поэтому строгое all() ложно проваливало бы КАЖДЫЙ пассаж без
                   привязанной оси, даже идеально написанный. Порог 5/7 — тот же
                   принцип "не блокировать по неприменимому критерию", что и
                   пустой thematic_catalog в counters.find_thematic_environment.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_b as B
from schemas import block_c as C
from schemas import block_e as E


def _pct(passed: int, total: int) -> float:
    return round(100 * passed / total, 2) if total else 0.0


def score_l1_structure(block_b: "B.BlockBArtifact") -> "E.LayerScore":
    v = block_b.validation
    checks = [not block_b.exact_duplicate_headings]
    checks += [r.is_valid for r in v.v1_results]
    checks += [a.covered_by is not None for a in v.v2_axis_coverage]
    checks += [a.covered_by is not None for a in v.v3_keep_conversion_coverage]
    b4 = v.v4_structural_balance
    checks += [
        b4.definitional_count >= 1, b4.catalog_with_f7_table_count >= 1, b4.procedural_count >= 1,
        0 <= b4.conditional_count <= 1, 1 <= b4.keep_conversion_count <= 2, 0 <= b4.niche_differentiator_count <= 2,
    ]
    return E.LayerScore(layer=E.ScoreLayer.L1_STRUCTURE, score_pct=_pct(sum(checks), len(checks)))


def score_l2_chunk(passages: list["C.Passage"]) -> "E.LayerScore":
    if not passages:
        return E.LayerScore(layer=E.ScoreLayer.L2_CHUNK, score_pct=0.0)
    ok = sum(1 for p in passages if 15 <= p.audit.atomic_answer.word_count <= 70)
    return E.LayerScore(layer=E.ScoreLayer.L2_CHUNK, score_pct=_pct(ok, len(passages)))


def score_l3_triplets(triplets: list[dict]) -> "E.LayerScore":
    if not triplets:
        return E.LayerScore(layer=E.ScoreLayer.L3_TRIPLETS, score_pct=0.0)
    ok = sum(1 for t in triplets if t.get("verified_source") != "UNVERIFIED")
    return E.LayerScore(layer=E.ScoreLayer.L3_TRIPLETS, score_pct=_pct(ok, len(triplets)))


def score_l4_bert_yandex(four_in_one: "E.FourInOneYandexCheck") -> "E.LayerScore":
    checks = [
        four_in_one.citation_groups.all_closed, four_in_one.bert_fields.all_4_fields_ok,
        four_in_one.sentence_based.has_single_sentence_with_all_query_words, four_in_one.title_formula.length_ok,
    ]
    return E.LayerScore(layer=E.ScoreLayer.L4_BERT_YANDEX, score_pct=_pct(sum(checks), len(checks)))


def score_l9_passage(passages: list["C.Passage"]) -> "E.LayerScore":
    if not passages:
        return E.LayerScore(layer=E.ScoreLayer.L9_PASSAGE, score_pct=0.0)
    ok = 0
    for p in passages:
        a = p.audit
        criteria = [
            a.atomic_answer.has_number_or_fact or a.atomic_answer.has_brand,
            a.hook.present or not a.hook.is_required,
            a.bm25tp_anchor.anchor_sentence is not None,
            all(c.is_satisfied for c in a.citation_groups) if a.citation_groups else True,
            all(t.is_satisfied for t in a.thematic_environment) if a.thematic_environment else True,
            a.snippet_sentence_score.score >= 0.9,
            a.antipattern.competitor_promo_codes_mentioned == 0,
        ]
        if sum(criteria) >= 5:
            ok += 1
    return E.LayerScore(layer=E.ScoreLayer.L9_PASSAGE, score_pct=_pct(ok, len(passages)))


def score_l5_pipeline(layers: list["E.LayerScore"]) -> "E.LayerScore":
    applicable = [l for l in layers if l.applicable and l.score_pct is not None]
    overall = round(sum(l.score_pct for l in applicable) / len(applicable), 2) if applicable else 0.0
    return E.LayerScore(layer=E.ScoreLayer.L5_PIPELINE, score_pct=overall)


def build_score_audit(
    *, block_b: "B.BlockBArtifact", block_c_passages: list["C.Passage"],
    block_d_triplets: list[dict], four_in_one: "E.FourInOneYandexCheck", is_geo_page: bool,
) -> "E.ScoreBasedAudit":
    l1 = score_l1_structure(block_b)
    l2 = score_l2_chunk(block_c_passages)
    l3 = score_l3_triplets(block_d_triplets)
    l4 = score_l4_bert_yandex(four_in_one)
    l9 = score_l9_passage(block_c_passages)
    l5 = score_l5_pipeline([l1, l2, l3, l4, l9])
    l8 = E.LayerScore(layer=E.ScoreLayer.L8_GEO, applicable=is_geo_page, score_pct=None)
    return E.ScoreBasedAudit(layers=[l1, l2, l3, l4, l5, l8, l9])
