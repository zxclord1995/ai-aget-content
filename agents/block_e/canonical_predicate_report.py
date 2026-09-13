"""
canonical_predicate_report.py — код-валидатор E.4 (правило 9.9, применение на
уровне финального текста). Переиспользует PREDICATE_ROOTS из
agents/block_a/predicate_extractor.py (Этап 3) — тот же словарь корней 13
канонических групп, здесь применённый не к SERP-сниппетам, а к финальным Block D
триплетам, чтобы проверить: реально ли опорный пассаж каждой топ-вершины
использует predicate хотя бы из 2 из top-3 canonical groups (норма 9.9).

top_predicate_groups (топ-3 канонические группы на вершину) уже посчитаны в A.9
(Block A, Этап 3, predicate_extractor.build_vertex_predicate_stats) — здесь не
пересчитываются, только сверяются с тем, что реально попало в текст через Block D.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from agents.block_a.predicate_extractor import PREDICATE_ROOTS

from schemas import block_e as E


def classify_predicate(predicate: str) -> str | None:
    """Тот же принцип, что predicate_extractor.py: substring-сопоставление по корню."""
    predicate_l = predicate.lower()
    for group, roots in PREDICATE_ROOTS.items():
        if any(root in predicate_l for root in roots):
            return group
    return None


def build_canonical_predicate_report(
    *, vertices_by_impr: list[dict], predicate_map_entries: list[dict], triplets: list[dict]
) -> "E.CanonicalPredicateReport":
    """
    vertices_by_impr — A.7 vertices, ОТСОРТИРОВАННЫЕ по impr_sum убыв. (задаёт impr_rank).
    predicate_map_entries — A.9 entries (vertex -> top_predicate_groups[:3]).
    triplets — Block D TripletRow.model_dump() список.
    """
    predicate_groups_by_vertex = {e["vertex"]: e.get("top_predicate_groups", []) for e in predicate_map_entries if "vertex" in e}

    rows = []
    for rank, v in enumerate(vertices_by_impr, start=1):
        vertex = v.get("vertex") if isinstance(v, dict) else None
        if not vertex:
            continue
        top3 = [g["group"] for g in predicate_groups_by_vertex.get(vertex, [])[:3]]
        if not top3:
            continue

        vertex_l = vertex.lower()
        used_groups: set[str] = set()
        for t in triplets:
            subject = t.get("subject", "")
            heading_path = t.get("heading_path", "")
            if vertex_l not in subject.lower() and vertex_l not in heading_path.lower():
                continue
            group = classify_predicate(t.get("predicate", ""))
            if group:
                used_groups.add(group)

        covered = sum(1 for g in top3 if g in used_groups)
        rows.append(
            E.VertexCanonicalRow(
                vertex=vertex, impr_rank=rank, canonical_groups_covered=min(covered, 3),
                gap_predicate_used=False,
            )
        )
    return E.CanonicalPredicateReport(rows=rows)
