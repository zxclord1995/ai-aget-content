"""
Алгоритм извлечения вершин-биграмм (правило 1.4i). Полностью алгоритмический —
n-граммы, фильтр по сущности, ordered-subsequence с допуском gap — счётная
логика, код, не LLM (ТЗ 2.5). Классификатор (LLM) в этот модуль не входит.

Вход — GscQueryRow из collector_gsc.py. Выход — таблица A.7 (без 5 столбцов
хвост-аналитики 9.7c и 6 столбцов predicate-данных 9.9 — те добавляются отдельно
predicate_extractor.py и слоем 9.7c, которые оперируют уже готовыми вершинами).
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from collector_gsc import GscQueryRow  # noqa: E402

_WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)


def _tokenize(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


@dataclass(frozen=True)
class VertexCandidate:
    vertex: str
    impr_sum: int
    n_queries: int
    member_queries: tuple[str, ...] = field(default_factory=tuple)


def _extract_ngrams(words: list[str], min_len: int = 2, max_len: int = 5) -> list[str]:
    ngrams = []
    for n in range(min_len, min(max_len, len(words)) + 1):
        for i in range(len(words) - n + 1):
            ngrams.append(" ".join(words[i : i + n]))
    return ngrams


def _contains_entity_word(ngram_words: list[str], entity_words: set[str]) -> bool:
    return any(w in entity_words for w in ngram_words)


def _matches_with_gap(vertex_words: list[str], query_words: list[str], max_gap: int) -> bool:
    """Правило 1.4i, шаг 3: vertex_words — ordered subsequence в query_words с gap<=max_gap
    между соседними словами вершины (допускает квалификаторы между ними)."""
    pos = -1
    for vw in vertex_words:
        found_idx = None
        for j in range(pos + 1, len(query_words)):
            if query_words[j] == vw:
                found_idx = j
                break
        if found_idx is None:
            return False
        if pos >= 0 and (found_idx - pos - 1) > max_gap:
            return False
        pos = found_idx
    return True


def extract_vertices(
    rows: list[GscQueryRow],
    entity_words: set[str],
    *,
    min_cluster_impr: int = 100,
    max_gap: int = 3,
    min_ngram_len: int = 2,
    max_ngram_len: int = 5,
) -> list[VertexCandidate]:
    """
    Правило 1.4i полностью:
      1. Смежные n-граммы 2-5 слов из каждого запроса, взвешенные его impr.
      2. Фильтр осмысленности — только n-граммы, содержащие слово главной сущности.
      3-4. Каждый запрос относится к самой длинной+тяжёлой вершине-кандидату
           (ordered subsequence, gap<=3), кандидаты — n-граммы с суммарным impr>=100.
    """
    entity_words_lower = {w.lower() for w in entity_words}

    # Шаг 1-2: кандидаты в вершины по суммарному impr n-граммы
    ngram_impr: dict[str, int] = defaultdict(int)
    tokenized_queries: list[tuple[GscQueryRow, list[str]]] = []
    for row in rows:
        words = _tokenize(row.query)
        tokenized_queries.append((row, words))
        for ngram in _extract_ngrams(words, min_ngram_len, max_ngram_len):
            ngram_words = ngram.split()
            if _contains_entity_word(ngram_words, entity_words_lower):
                ngram_impr[ngram] += row.impressions

    candidate_vertices = {ng: impr for ng, impr in ngram_impr.items() if impr >= min_cluster_impr}
    if not candidate_vertices:
        return []

    # Шаг 3-4: назначение каждого запроса самой длинной+тяжёлой подходящей вершине
    assigned_impr: dict[str, int] = defaultdict(int)
    assigned_queries: dict[str, list[str]] = defaultdict(list)

    for row, words in tokenized_queries:
        matches: list[tuple[str, int, int]] = []  # (vertex, word_count, candidate_impr)
        for vertex, cand_impr in candidate_vertices.items():
            vwords = vertex.split()
            if _matches_with_gap(vwords, words, max_gap):
                matches.append((vertex, len(vwords), cand_impr))
        if not matches:
            continue
        matches.sort(key=lambda t: (-t[1], -t[2]))
        best_vertex = matches[0][0]
        assigned_impr[best_vertex] += row.impressions
        assigned_queries[best_vertex].append(row.query)

    results = [
        VertexCandidate(
            vertex=vertex,
            impr_sum=assigned_impr[vertex],
            n_queries=len(assigned_queries[vertex]),
            member_queries=tuple(assigned_queries[vertex]),
        )
        for vertex in assigned_impr
    ]
    results.sort(key=lambda v: v.impr_sum, reverse=True)
    return results


def coverage_pct(vertices: list[VertexCandidate], total_core_impr: int) -> float:
    """Правило 1.4i, шаг 5: покрытие вершинами от суммарного impr ядра (норма >=95%)."""
    if total_core_impr == 0:
        return 0.0
    covered = sum(v.impr_sum for v in vertices)
    return round(100 * covered / total_core_impr, 2)
