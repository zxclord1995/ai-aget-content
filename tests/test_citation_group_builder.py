"""
Тесты citation_group_builder.py — A.3 цитатные группы: топ-15 биграмм + топ-15
триграмм из GSC-хвостов по impr-весу (правило 2.2c).

Запуск: cd "AI agent content" && python3 -m pytest tests/test_citation_group_builder.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "agents" / "block_a") not in sys.path:
    sys.path.insert(0, str(_ROOT / "agents" / "block_a"))

import citation_group_builder as CGB  # noqa: E402
from collector_gsc import GscQueryRow  # noqa: E402


def test_ranks_bigrams_by_summed_impressions():
    rows = [
        GscQueryRow(query="промокод бетбум на сегодня", impressions=100),
        GscQueryRow(query="промокод бетбум при регистрации", impressions=50),
        GscQueryRow(query="фрибет бетбум на сегодня", impressions=30),
    ]
    bigrams, _trigrams = CGB.build_citation_groups(rows)
    phrases = [c.phrase for c in bigrams]
    assert "промокод бетбум" in phrases
    # "промокод бетбум" встречается в двух запросах: 100 + 50 = 150 impr
    promo_bb = next(c for c in bigrams if c.phrase == "промокод бетбум")
    assert promo_bb.impr_sum == 150
    assert promo_bb.n_words == 2


def test_ranks_trigrams_by_summed_impressions():
    rows = [
        GscQueryRow(query="промокод бетбум на сегодня", impressions=100),
        GscQueryRow(query="актуальный промокод бетбум на сегодня", impressions=20),
    ]
    _bigrams, trigrams = CGB.build_citation_groups(rows)
    on_today = next(c for c in trigrams if c.phrase == "бетбум на сегодня")
    assert on_today.impr_sum == 120
    assert on_today.n_words == 3


def test_excludes_core_vertex_query_from_tails():
    rows = [
        GscQueryRow(query="промокод бетбум", impressions=1000),  # core vertex — исключается
        GscQueryRow(query="промокод бетбум на сегодня", impressions=50),
    ]
    bigrams, _trigrams = CGB.build_citation_groups(rows, core_vertex_query="промокод бетбум")
    promo_bb = next(c for c in bigrams if c.phrase == "промокод бетбум")
    # Только из второй строки (50), не 1000+50 — первая строка исключена как core vertex
    assert promo_bb.impr_sum == 50


def test_caps_at_top_n():
    rows = [
        GscQueryRow(query=f"слово{i} другое{i}", impressions=100 - i)
        for i in range(20)
    ]
    bigrams, trigrams = CGB.build_citation_groups(rows, top_n=15)
    assert len(bigrams) == 15
    assert len(trigrams) == 0  # 2-словные запросы не дают триграмм


def test_empty_rows_returns_empty_lists():
    bigrams, trigrams = CGB.build_citation_groups([])
    assert bigrams == []
    assert trigrams == []


def test_short_query_produces_no_ngrams_of_that_length():
    rows = [GscQueryRow(query="бетбум", impressions=10)]
    bigrams, trigrams = CGB.build_citation_groups(rows)
    assert bigrams == []
    assert trigrams == []


def test_results_sorted_descending_by_impr_sum():
    rows = [
        GscQueryRow(query="а б", impressions=10),
        GscQueryRow(query="в г", impressions=50),
        GscQueryRow(query="д е", impressions=30),
    ]
    bigrams, _trigrams = CGB.build_citation_groups(rows)
    impr_sums = [c.impr_sum for c in bigrams]
    assert impr_sums == sorted(impr_sums, reverse=True)
