"""
Тесты доработки B (Bold-Anchor методология, v7.3/v8.2) и G (Geo-overlay, Часть 8).

Запуск: cd "AI agent content" && python3 -m pytest tests/ -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_a import bold_anchor_overlay as BAO  # noqa: E402
from agents.block_c import bold_anchor_validator as BAV  # noqa: E402
from agents.block_e import bold_anchor_checklist as BAC  # noqa: E402
from agents.block_e import geo_checklist as GEO  # noqa: E402

from schemas import block_a as A  # noqa: E402


# ---------------------------------------------------------------------------
# B — bold_anchor_overlay.py (Block A)
# ---------------------------------------------------------------------------


class _FakeGscRow:
    def __init__(self, query: str, impressions: int = 10):
        self.query = query
        self.impressions = impressions


def test_count_matching_queries_uses_set_containment():
    rows = [_FakeGscRow("промокод бетбум на сегодня"), _FakeGscRow("совсем другой запрос")]
    assert BAO.count_matching_queries("промокод бетбум", rows) == 1


def test_compute_forecast_keys_zero_when_no_matching_queries():
    rows = [_FakeGscRow("ничего общего")]
    forecast = BAO.compute_forecast_keys(parent_phrase="промокод бетбум", family_size=5, max_domains=2, gsc_rows=rows)
    assert forecast == 0


def test_compute_forecast_keys_positive_when_queries_match():
    rows = [_FakeGscRow("промокод бетбум сегодня"), _FakeGscRow("промокод бетбум сейчас")]
    forecast = BAO.compute_forecast_keys(parent_phrase="промокод бетбум", family_size=6, max_domains=2, gsc_rows=rows)
    assert forecast > 0


def test_find_contains_vertices_matches_substring():
    result = BAO.find_contains_vertices("промокод бетбум на сегодня", ["промокод бетбум", "фрибет"])
    assert result == ["промокод бетбум"]


# ---------------------------------------------------------------------------
# B — bold_anchor_validator.py (Block C)
# ---------------------------------------------------------------------------


def test_validate_anchor_anatomy_accepts_normal_phrase():
    ok, problems = BAV.validate_anchor_anatomy("Промокод бетбум на сегодня даёт фрибет 10000 рублей")
    assert ok is True
    assert problems == []


def test_validate_anchor_anatomy_rejects_too_short():
    ok, problems = BAV.validate_anchor_anatomy("Промокод бетбум")
    assert ok is False
    assert any("длина" in p for p in problems)


def test_validate_anchor_anatomy_rejects_quoted_phrase():
    ok, problems = BAV.validate_anchor_anatomy('«Промокод бетбум на сегодня даёт фрибет 10000 рублей»')
    assert ok is False
    assert any("кавыч" in p for p in problems)


def test_validate_anchor_anatomy_rejects_banned_start_connector():
    ok, problems = BAV.validate_anchor_anatomy("Однако промокод бетбум на сегодня даёт фрибет игрокам")
    assert ok is False
    assert any("связк" in p for p in problems)


def test_check_anti_copy_zero_for_identical_phrase():
    assert BAV.check_anti_copy("Промокод бетбум на сегодня", "Промокод бетбум на сегодня") == 0.0


def test_check_anti_copy_high_for_mostly_different_words():
    pct = BAV.check_anti_copy("Совершенно другая фраза без пересечений вовсе", "Промокод бетбум на сегодня")
    assert pct == 100.0


def test_find_anchor_in_passage_true_when_present_in_first_sentences():
    text = "Промокод бетбум на сегодня даёт фрибет 10000 рублей. Дальше идёт текст, не важный для проверки."
    assert BAV.find_anchor_in_passage("промокод бетбум на сегодня", text) is True


def test_find_anchor_in_passage_false_when_absent():
    text = "Совсем другой текст без якоря вообще."
    assert BAV.find_anchor_in_passage("промокод бетбум на сегодня", text) is False


def test_find_anchor_in_passage_false_when_only_in_later_sentence():
    text = "Первое предложение ни о чём. Второе тоже ни о чём. Третье тоже. Промокод бетбум на сегодня — здесь, но поздно."
    assert BAV.find_anchor_in_passage("промокод бетбум на сегодня", text, max_sentence_position=3) is False


# ---------------------------------------------------------------------------
# B — bold_anchor_checklist.py (Block E)
# ---------------------------------------------------------------------------


def test_match_family_to_heading_picks_best_overlap():
    families = [
        {"parent_phrase": "промокод бетбум на сегодня", "fs_adjusted": 10},
        {"parent_phrase": "совсем другая тема фрибет", "fs_adjusted": 5},
    ]
    match = BAC.match_family_to_heading("Промокод BetBoom на сегодня", [], families)
    assert match["parent_phrase"] == "промокод бетбум на сегодня"


def test_match_family_to_heading_none_when_no_overlap():
    families = [{"parent_phrase": "совсем другая тема", "fs_adjusted": 5}]
    assert BAC.match_family_to_heading("Промокод BetBoom", [], families) is None


def test_build_bold_anchor_checklist_full_coverage():
    families = [{"parent_phrase": "промокод бетбум на сегодня", "fs_adjusted": 10}]
    content_rows = [{"heading": "Промокод бетбум на сегодня", "axis_keywords": []}]
    passages = {"Промокод бетбум на сегодня": "Промокод бетбум на сегодня даёт фрибет игрокам. Далее текст."}
    result = BAC.build_bold_anchor_checklist(families=families, content_rows=content_rows, passage_texts_by_heading=passages)
    assert result["matched"] == 1
    assert result["found_verbatim"] == 1
    assert result["coverage_pct"] == 100.0
    assert result["anatomy_failures"] == []


def test_build_bold_anchor_checklist_flags_missing_anchor_in_text():
    families = [{"parent_phrase": "промокод бетбум сегодня", "fs_adjusted": 10}]
    content_rows = [{"heading": "Промокод бетбум сегодня", "axis_keywords": []}]
    passages = {"Промокод бетбум сегодня": "Совсем другой текст без якоря."}
    result = BAC.build_bold_anchor_checklist(families=families, content_rows=content_rows, passage_texts_by_heading=passages)
    assert result["matched"] == 1
    assert result["found_verbatim"] == 0
    assert result["coverage_pct"] == 0.0


# ---------------------------------------------------------------------------
# G — geo_checklist.py (Block E)
# ---------------------------------------------------------------------------


def test_check_geo_anchor_in_title_h1_true_when_both_contain_toponym():
    assert GEO.check_geo_anchor_in_title_h1(title="Стоматология Хамовники", h1="Стоматология в Хамовники", primary_toponym="Хамовники") is True


def test_check_geo_anchor_in_title_h1_false_when_h1_missing_toponym():
    assert GEO.check_geo_anchor_in_title_h1(title="Стоматология Хамовники", h1="Стоматология рядом", primary_toponym="Хамовники") is False


def test_check_geo_hierarchy_requires_3_levels_for_city_hierarchy():
    text = "Стоматология в Хамовники, Москва, Россия — работает ежедневно. " + "текст " * 200
    assert GEO.check_geo_hierarchy_in_first_200_words(full_text=text, geo_hierarchy=["Хамовники", "Москва", "Россия"]) is True


def test_check_geo_hierarchy_false_when_levels_missing():
    text = "Стоматология в Хамовники — работает ежедневно. " + "текст " * 200
    assert GEO.check_geo_hierarchy_in_first_200_words(full_text=text, geo_hierarchy=["Хамовники", "Москва", "Россия"]) is False


def test_check_geocoded_address_true_with_postal_code():
    assert GEO.check_geocoded_address(full_text="Индекс 119991, приезжайте", postal_code="119991") is True


def test_check_geocoded_address_true_with_street_house_pattern():
    assert GEO.check_geocoded_address(full_text="улица Тимура Фрунзе дом 11", postal_code=None) is True


def test_check_geocoded_address_false_without_address():
    assert GEO.check_geocoded_address(full_text="м. Парк культуры", postal_code=None) is False


def test_check_neighbor_geo_coverage_true_when_enough_mentioned():
    text = "Обслуживаем Арбат, Якиманка, Пресненский район."
    assert GEO.check_neighbor_geo_coverage(full_text=text, neighbor_locations=["Арбат", "Якиманка", "Пресненский"], min_required=3) is True


def test_check_neighbor_geo_coverage_false_when_too_few():
    text = "Обслуживаем только Арбат."
    assert GEO.check_neighbor_geo_coverage(full_text=text, neighbor_locations=["Арбат", "Якиманка", "Пресненский"], min_required=3) is False


def test_check_grammatical_geo_connection_counts_occurrences():
    text = "Стоматология в Хамовники работает. Стоматология в Хамовники принимает. Стоматология в Хамовники рядом с метро."
    assert GEO.check_grammatical_geo_connection(full_text=text, main_entity="стоматология", geo_scope="Хамовники, Москва", min_required=3) is True


def test_check_lsq_coverage_returns_uncovered_list():
    uncovered = GEO.check_lsq_coverage(
        locally_significant_queries=["стоматология рядом метро", "стоматология круглосуточно"],
        skeleton_headings=["Стоматология рядом метро Парк культуры"], faq_questions=[],
    )
    assert uncovered == ["стоматология круглосуточно"]


def test_check_mention_channels_counts_correctly():
    count = GEO.check_mention_channels(
        primary_toponym="Хамовники", title="Стоматология Хамовники", meta_description="x",
        h1="Стоматология в Хамовники", content_headings=["Хамовники: зоны обслуживания"],
        content_text="Работаем в Хамовники.",
    )
    assert count == 4


def test_check_currency_format_consistent_flags_mixed_currencies():
    assert GEO.check_currency_format_consistent(full_text="Цена 100 ₽ или $10") is False
    assert GEO.check_currency_format_consistent(full_text="Цена 100 ₽ или 200 ₽") is True


def test_check_no_8800_as_primary_requires_city_code():
    assert GEO.check_no_8800_as_primary(full_text="Звоните 8 800 555-35-35", phone_city_code="+7 495") is False
    assert GEO.check_no_8800_as_primary(full_text="Звоните +7 495 123-45-67 или 8 800 555-35-35", phone_city_code="+7 495") is True
    assert GEO.check_no_8800_as_primary(full_text="Звоните +7 495 123-45-67", phone_city_code="+7 495") is True


def test_check_no_city_list_spam_detects_comma_listing():
    spam_text = "Москва, СПб, Екатеринбург, Казань, Новосибирск, Нижний Новгород работают."
    assert GEO.check_no_city_list_spam(full_text=spam_text) is False


def test_check_no_city_list_spam_passes_normal_text():
    assert GEO.check_no_city_list_spam(full_text="Мы обслуживаем Москву и Подмосковье, а также соседние регионы.") is True


def test_check_no_forbidden_high_sensitivity_phrases_detects_them():
    found = GEO.check_no_forbidden_high_sensitivity_phrases(full_text="Мы работаем дистанционно по всей стране.")
    assert len(found) == 2


def test_check_disambiguation_present_true_with_qualifier_nearby():
    text = "Город Орёл, областной центр Орловской области, известен своей историей."
    assert GEO.check_disambiguation_present(full_text=text, primary_toponym="Орёл") is True


def test_check_disambiguation_present_false_without_qualifier():
    text = "Орёл красивый и древний."
    assert GEO.check_disambiguation_present(full_text=text, primary_toponym="Орёл") is False


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
