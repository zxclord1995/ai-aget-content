"""
Тесты pfs_builder.py — A.5 Product Fact Sheet (правило 1.4b-EXT, Official Source
Layer). Синтетические SerpSnippetRow-подобные объекты, без реальных файлов.

Запуск: cd "AI agent content" && python3 -m pytest tests/test_pfs_builder.py -v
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

import pfs_builder as PFS  # noqa: E402


@dataclass(frozen=True)
class _FakeSerpRow:
    domain: str
    base_domain: str
    text_bold: str | None


# ---------------------------------------------------------------------------
# extract_promo_codes
# ---------------------------------------------------------------------------


def test_extract_promo_codes_finds_uppercase_latin_code():
    assert PFS.extract_promo_codes("Введи промокод SHADOWKEK в разделе") == ["SHADOWKEK"]


def test_extract_promo_codes_excludes_brand_words():
    codes = PFS.extract_promo_codes("BETBOOM даёт промокод SHADOWKEK", exclude_words={"betboom"})
    assert codes == ["SHADOWKEK"]


def test_extract_promo_codes_ignores_mixed_case_brand_name():
    # "BetBoom" (смешанный регистр) не проходит \b[A-Z][A-Z0-9]{4,}\b
    assert PFS.extract_promo_codes("Промокод BetBoom SPORTS даёт фрибет") == ["SPORTS"]


def test_extract_promo_codes_ignores_short_codes():
    assert PFS.extract_promo_codes("Введи код ABC в форме") == []


def test_extract_promo_codes_empty_text_returns_empty():
    assert PFS.extract_promo_codes("") == []


# ---------------------------------------------------------------------------
# build_official_promo_code_rows
# ---------------------------------------------------------------------------


def test_official_rows_only_from_matching_domain():
    rows = [
        _FakeSerpRow(domain="betboom.ru", base_domain="betboom.ru", text_bold="Промокод SHADOWKEK"),
        _FakeSerpRow(domain="tiu.ru", base_domain="tiu.ru", text_bold="Промокод FAKESITECODE"),
    ]
    result = PFS.build_official_promo_code_rows(serp_rows=rows, official_domain="betboom.ru")
    assert len(result) == 1
    assert result[0].value == "SHADOWKEK"
    assert result[0].confidence == 1.0


def test_official_rows_matches_subdomain():
    rows = [_FakeSerpRow(domain="www.betboom.ru", base_domain="betboom.ru", text_bold="Промокод SHADOWKEK")]
    result = PFS.build_official_promo_code_rows(serp_rows=rows, official_domain="betboom.ru")
    assert len(result) == 1


def test_official_rows_counts_duplicates():
    rows = [
        _FakeSerpRow(domain="betboom.ru", base_domain="betboom.ru", text_bold="Промокод SHADOWKEK"),
        _FakeSerpRow(domain="betboom.ru", base_domain="betboom.ru", text_bold="SHADOWKEK промокод"),
    ]
    result = PFS.build_official_promo_code_rows(serp_rows=rows, official_domain="betboom.ru")
    assert result[0].duplicates_in_serp == 2


def test_official_rows_empty_domain_returns_empty():
    rows = [_FakeSerpRow(domain="betboom.ru", base_domain="betboom.ru", text_bold="SHADOWKEK")]
    assert PFS.build_official_promo_code_rows(serp_rows=rows, official_domain="") == []


def test_official_rows_excludes_brand_words():
    rows = [_FakeSerpRow(domain="betboom.ru", base_domain="betboom.ru", text_bold="BETBOOM SHADOWKEK")]
    result = PFS.build_official_promo_code_rows(serp_rows=rows, official_domain="betboom.ru", brand_words={"betboom"})
    assert [r.value for r in result] == ["SHADOWKEK"]


# ---------------------------------------------------------------------------
# build_serp_consensus_promo_code_rows
# ---------------------------------------------------------------------------


def test_consensus_rows_require_3_independent_domains():
    bodies = {
        "a.ru": "Промокод RBMAX даёт фрибет",
        "b.ru": "Используйте RBMAX сейчас",
    }
    assert PFS.build_serp_consensus_promo_code_rows(competitor_body_texts_by_domain=bodies) == []


def test_consensus_rows_pass_at_3_domains():
    bodies = {
        "a.ru": "Промокод RBMAX даёт фрибет",
        "b.ru": "Используйте RBMAX сейчас",
        "c.ru": "RBMAX — код для новых игроков",
    }
    result = PFS.build_serp_consensus_promo_code_rows(competitor_body_texts_by_domain=bodies)
    assert len(result) == 1
    assert result[0].value == "RBMAX"
    assert result[0].confidence == 0.9
    assert result[0].source_consensus_count == 3


def test_consensus_rows_excludes_codes_already_in_osl():
    bodies = {"a.ru": "SHADOWKEK", "b.ru": "SHADOWKEK", "c.ru": "SHADOWKEK"}
    result = PFS.build_serp_consensus_promo_code_rows(
        competitor_body_texts_by_domain=bodies, exclude_codes={"SHADOWKEK"},
    )
    assert result == []


def test_consensus_rows_excludes_other_brand_names():
    """
    Реальный найденный случай (2026-09-28, прогон legalbet_promokod_baltbet):
    страница про промокод "Балтбет", 5 конкурентов упомянули "BETBOOM" (другой
    букмекер) где-то на своих страницах — консенсус-fallback подставил его как
    "промокод Балтбет". other_brand_words — защита от именно этого класса бага
    (тот же класс, что докстринг модуля уже описывает для инцидента BetBoom/Pari).
    """
    bodies = {
        "a.ru": "BETBOOM даёт бонус", "b.ru": "Также BETBOOM", "c.ru": "BETBOOM топ БК",
    }
    result = PFS.build_serp_consensus_promo_code_rows(
        competitor_body_texts_by_domain=bodies, other_brand_words={"BETBOOM"},
    )
    assert result == []


def test_consensus_rows_keeps_real_code_alongside_excluded_brand():
    bodies = {
        "a.ru": "BETBOOM RBMAX", "b.ru": "BETBOOM RBMAX", "c.ru": "BETBOOM RBMAX",
    }
    result = PFS.build_serp_consensus_promo_code_rows(
        competitor_body_texts_by_domain=bodies, other_brand_words={"BETBOOM"},
    )
    assert [r.value for r in result] == ["RBMAX"]


# ---------------------------------------------------------------------------
# build_pfs_rows — integration of both layers
# ---------------------------------------------------------------------------


def test_build_pfs_rows_prefers_osl_over_consensus_for_same_code():
    serp_rows = [_FakeSerpRow(domain="betboom.ru", base_domain="betboom.ru", text_bold="SHADOWKEK")]
    bodies = {"a.ru": "SHADOWKEK", "b.ru": "SHADOWKEK", "c.ru": "SHADOWKEK"}
    result = PFS.build_pfs_rows(
        serp_rows=serp_rows, official_domain="betboom.ru", competitor_body_texts_by_domain=bodies,
    )
    assert len(result) == 1  # не задвоено между OSL и consensus
    assert result[0].confidence == 1.0


def test_build_pfs_rows_combines_osl_and_consensus_for_different_codes():
    serp_rows = [_FakeSerpRow(domain="betboom.ru", base_domain="betboom.ru", text_bold="SHADOWKEK")]
    bodies = {"a.ru": "RBMAX", "b.ru": "RBMAX", "c.ru": "RBMAX"}
    result = PFS.build_pfs_rows(
        serp_rows=serp_rows, official_domain="betboom.ru", competitor_body_texts_by_domain=bodies,
    )
    values = {r.value: r.confidence for r in result}
    assert values == {"SHADOWKEK": 1.0, "RBMAX": 0.9}


def test_build_pfs_rows_no_official_domain_falls_back_to_consensus_only():
    bodies = {"a.ru": "RBMAX", "b.ru": "RBMAX", "c.ru": "RBMAX"}
    result = PFS.build_pfs_rows(serp_rows=[], official_domain=None, competitor_body_texts_by_domain=bodies)
    assert len(result) == 1
    assert result[0].value == "RBMAX"


def test_build_pfs_rows_excludes_other_brand_words_end_to_end():
    bodies = {"a.ru": "BETBOOM", "b.ru": "BETBOOM", "c.ru": "BETBOOM"}
    result = PFS.build_pfs_rows(
        serp_rows=[], official_domain=None, competitor_body_texts_by_domain=bodies,
        other_brand_words={"BETBOOM"},
    )
    assert result == []
