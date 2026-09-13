"""
Тесты catalog_builder.py — A.2 catalog, узкий срез: детектор "чужих промокодов"
(T20/DO_NOT_MENTION) для антипаттерна 2.6b.

Запуск: cd "AI agent content" && python3 -m pytest tests/test_catalog_builder.py -v
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "agents" / "block_a") not in sys.path:
    sys.path.insert(0, str(_ROOT / "agents" / "block_a"))

import catalog_builder as CB  # noqa: E402
from schemas import block_a as A  # noqa: E402


@dataclass(frozen=True)
class _FakeSerpRow:
    domain: str
    base_domain: str
    text_bold: str | None


def test_finds_foreign_code_on_competitor_domain():
    rows = [_FakeSerpRow(domain="competitor.ru", base_domain="competitor.ru", text_bold="Промокод RIVALCODE даёт бонус")]
    cluster = CB.build_competitor_promo_codes_cluster(
        serp_rows=rows, competitor_domains={"competitor.ru"}, own_codes=set(),
    )
    assert cluster is not None
    assert cluster.frequency_tier == A.FrequencyTier.DO_NOT_MENTION
    assert cluster.main_words == ["RIVALCODE"]
    assert cluster.cluster_id == "T20"


def test_excludes_own_codes():
    rows = [_FakeSerpRow(domain="competitor.ru", base_domain="competitor.ru", text_bold="Промокод MYCODE даёт бонус")]
    cluster = CB.build_competitor_promo_codes_cluster(
        serp_rows=rows, competitor_domains={"competitor.ru"}, own_codes={"MYCODE"},
    )
    assert cluster is None


def test_ignores_domains_outside_competitor_set():
    rows = [_FakeSerpRow(domain="random-noise.ru", base_domain="random-noise.ru", text_bold="Промокод NOISE1234")]
    cluster = CB.build_competitor_promo_codes_cluster(
        serp_rows=rows, competitor_domains={"competitor.ru"}, own_codes=set(),
    )
    assert cluster is None


def test_excludes_brand_words():
    rows = [_FakeSerpRow(domain="competitor.ru", base_domain="competitor.ru", text_bold="BETBOOM RIVALCODE")]
    cluster = CB.build_competitor_promo_codes_cluster(
        serp_rows=rows, competitor_domains={"competitor.ru"}, own_codes=set(), brand_words={"betboom"},
    )
    assert cluster.main_words == ["RIVALCODE"]


def test_returns_none_when_no_foreign_codes_found():
    rows = [_FakeSerpRow(domain="competitor.ru", base_domain="competitor.ru", text_bold="просто текст без кода")]
    cluster = CB.build_competitor_promo_codes_cluster(
        serp_rows=rows, competitor_domains={"competitor.ru"}, own_codes=set(),
    )
    assert cluster is None


def test_deduplicates_and_sorts_codes():
    rows = [
        _FakeSerpRow(domain="competitor.ru", base_domain="competitor.ru", text_bold="ZCODE1 промокод"),
        _FakeSerpRow(domain="competitor.ru", base_domain="competitor.ru", text_bold="ACODE2 и ZCODE1"),
    ]
    cluster = CB.build_competitor_promo_codes_cluster(
        serp_rows=rows, competitor_domains={"competitor.ru"}, own_codes=set(),
    )
    assert cluster.main_words == ["ACODE2", "ZCODE1"]


def test_matches_by_base_domain_too():
    rows = [_FakeSerpRow(domain="www.competitor.ru", base_domain="competitor.ru", text_bold="RIVALCODE")]
    cluster = CB.build_competitor_promo_codes_cluster(
        serp_rows=rows, competitor_domains={"competitor.ru"}, own_codes=set(),
    )
    assert cluster is not None
