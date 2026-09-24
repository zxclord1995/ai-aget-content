"""
Тесты харвест-паспорта (SPEC legalbet-text П1, план "Внедрение приёмов из
legalbet-skill", пункт 1.5): source_class на SerpSnippetRow, исключение
собственного домена из живого харвеста, boilerplate-фильтр bold_family_builder.
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_a import bold_family_builder as BFB  # noqa: E402
from agents.block_a import collector_serp as CS  # noqa: E402
from agents.block_a import live_serp_collector as LSC  # noqa: E402


# ---------------------------------------------------------------------------
# classify_source_class
# ---------------------------------------------------------------------------


def test_featured_snippet_classified_as_lead():
    assert CS.classify_source_class(title_bold=None, text_bold="что-то", is_featured=True) == "lead"


def test_title_only_classified_as_meta():
    assert CS.classify_source_class(title_bold="Промокод бетбум", text_bold=None, is_featured=False) == "meta"


def test_list_markers_classified_as_list():
    text = "1. Зарегистрируйтесь\n2. Введите промокод\n3. Пополните счёт"
    assert CS.classify_source_class(title_bold=None, text_bold=text, is_featured=False) == "list"


def test_plain_text_classified_as_body():
    assert CS.classify_source_class(title_bold=None, text_bold="Промокод даёт фрибет 10000 рублей.", is_featured=False) == "body"


def test_nothing_present_classified_as_unknown():
    assert CS.classify_source_class(title_bold=None, text_bold=None, is_featured=False) == "unknown"


# ---------------------------------------------------------------------------
# _exclude_own_domain (У1)
# ---------------------------------------------------------------------------


def _row(base_domain: str) -> CS.SerpSnippetRow:
    return CS.SerpSnippetRow(
        query="промокод бетбум", position=1, url=f"https://{base_domain}/x",
        domain=base_domain, base_domain=base_domain, title_bold=None, text_bold="x", is_featured=False,
    )


def test_exclude_own_domain_filters_matching_base_domain():
    rows = [_row("legalbet.ru"), _row("sport.vbr.ru"), _row("metaratings.ru")]
    result = LSC._exclude_own_domain(rows, "legalbet.ru")
    assert {r.base_domain for r in result} == {"sport.vbr.ru", "metaratings.ru"}


def test_exclude_own_domain_handles_www_prefix_without_over_stripping():
    rows = [_row("legalbet.ru"), _row("winrating.ru")]  # "winrating" начинается на "wi", не "www"
    result = LSC._exclude_own_domain(rows, "www.legalbet.ru")
    domains = {r.base_domain for r in result}
    assert domains == {"winrating.ru"}


def test_exclude_own_domain_none_is_noop():
    rows = [_row("legalbet.ru"), _row("sport.vbr.ru")]
    assert LSC._exclude_own_domain(rows, None) == rows


# ---------------------------------------------------------------------------
# Boilerplate-фильтр bold_family_builder
# ---------------------------------------------------------------------------


def test_tokenize_drops_boilerplate_words_but_keeps_niche_terms():
    words = BFB._tokenize("Промокод бетбум на авг 2026 — читать далее на sovsport.com про регистрацию")
    # "авг", "com", "читать", "далее" — boilerplate; "регистрация" (содержательный
    # для ниши беттинга термин) и "sovsport" (не входит в список целиком) остаются.
    assert "авг" not in words
    assert "com" not in words
    assert "читать" not in words
    assert "далее" not in words
    assert "регистрацию" in words
    assert "sovsport" in words


def test_build_bold_families_does_not_form_family_around_pure_boilerplate():
    # Общий домен-мусор "sovsport", "com" повторяется у нескольких доноров, но
    # реальная n-грамма ("промокод бетбум фрибет рублей") тоже общая — семья
    # должна собраться вокруг содержательной фразы, а не вокруг мусора.
    bold_texts = [
        ("a.ru", "промокод бетбум даёт фрибет 10000 рублей за регистрацию sovsport com"),
        ("b.ru", "промокод бетбум даёт фрибет 10000 рублей быстро sovsport com"),
        ("c.ru", "промокод бетбум даёт фрибет 10000 рублей новым игрокам sovsport com"),
    ]
    families = BFB.build_bold_families(bold_texts, gsc_rows=[], min_domain_freq=2, min_family_size=3, min_max_domains=3)
    assert families
    assert "sovsport" not in families[0].parent_phrase
    assert "com" not in families[0].parent_phrase.split()


def test_build_bold_families_defaults_dominant_source_class_to_unknown_without_it():
    """Старые 2-элементные (domain, text) вызовы не ломаются — source_class отсутствует."""
    bold_texts = [
        ("a.ru", "промокод бетбум даёт фрибет 10000 рублей за регистрацию быстро"),
        ("b.ru", "промокод бетбум даёт фрибет 10000 рублей быстро сегодня"),
        ("c.ru", "промокод бетбум даёт фрибет 10000 рублей новым игрокам сразу"),
    ]
    families = BFB.build_bold_families(bold_texts, gsc_rows=[], min_domain_freq=2, min_family_size=3, min_max_domains=3)
    assert families
    assert families[0].dominant_source_class == "unknown"


def test_build_bold_families_computes_dominant_source_class_from_majority():
    """3-элементные (domain, text, source_class) — семья наследует самый частый класс."""
    bold_texts = [
        ("a.ru", "промокод бетбум даёт фрибет 10000 рублей за регистрацию быстро", "body"),
        ("b.ru", "промокод бетбум даёт фрибет 10000 рублей быстро сегодня", "body"),
        ("c.ru", "промокод бетбум даёт фрибет 10000 рублей новым игрокам сразу", "lead"),
    ]
    families = BFB.build_bold_families(bold_texts, gsc_rows=[], min_domain_freq=2, min_family_size=3, min_max_domains=3)
    assert families
    assert families[0].dominant_source_class == "body"


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-v"]))
