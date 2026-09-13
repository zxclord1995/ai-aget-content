"""
Тесты agents/block_a/catalog_entity_extractor.py — код-этап (merge/консенсус),
без LLM: см. докстринг модуля про 1-вызов-на-документ + StubCatalogEntityExtractorClient
для полностью детерминированного покрытия. Схема нишево-нейтральна: attributes —
произвольные {key, value}, набор ключей задаёт вызывающая сторона (attribute_hints),
поэтому тесты нарочно берут ключи из РАЗНЫХ ниш (беттинг и МФО), чтобы не завязывать
модуль на конкретную посадочную страницу.

Запуск: cd "AI agent content" && python3 -m pytest tests/test_catalog_entity_extractor.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_a.catalog_entity_extractor import (  # noqa: E402
    CatalogAttribute,
    CatalogEntityDraft,
    CatalogExtractionBatch,
    CatalogRow,
    StubCatalogEntityExtractorClient,
    build_user_content,
    catalog_rows_to_key_facts,
    merge_catalog_entities,
)


def test_merge_groups_by_normalized_brand_case_insensitively():
    b1 = CatalogExtractionBatch(entities=[CatalogEntityDraft(brand="Winline")])
    b2 = CatalogExtractionBatch(entities=[CatalogEntityDraft(brand="  winline  ")])
    rows = merge_catalog_entities([("doc1", b1), ("doc2", b2)])
    assert len(rows) == 1
    assert rows[0].source_count == 2
    assert rows[0].confident is True


def test_merge_does_not_double_count_same_brand_twice_in_one_document():
    b1 = CatalogExtractionBatch(entities=[
        CatalogEntityDraft(brand="Fonbet"),
        CatalogEntityDraft(brand="Fonbet", attributes=[CatalogAttribute(key="promo_code", value="X")]),
    ])
    rows = merge_catalog_entities([("doc1", b1)])
    assert len(rows) == 1
    assert rows[0].source_count == 1  # один документ -> один источник, а не два
    assert rows[0].confident is False


def test_merge_is_niche_agnostic_arbitrary_attribute_keys():
    """Ключи атрибутов — произвольные строки от вызывающей стороны, не часть схемы.
    Проверяем на ключах из ДВУХ разных ниш (беттинг и МФО) одним вызовом."""
    b1 = CatalogExtractionBatch(entities=[
        CatalogEntityDraft(brand="BK1", attributes=[CatalogAttribute(key="license_number", value="Л1")]),
        CatalogEntityDraft(brand="MFO1", attributes=[CatalogAttribute(key="max_rate_percent_day", value="0.8")]),
    ])
    rows = merge_catalog_entities([("doc1", b1)])
    by_brand = {r.brand: r for r in rows}
    assert by_brand["BK1"].attributes == {"license_number": "Л1"}
    assert by_brand["MFO1"].attributes == {"max_rate_percent_day": "0.8"}


def test_merge_flags_conflict_and_keeps_most_common_value():
    def _bk(value: str) -> CatalogExtractionBatch:
        return CatalogExtractionBatch(entities=[
            CatalogEntityDraft(brand="BK", attributes=[CatalogAttribute(key="license_number", value=value)])
        ])

    rows = merge_catalog_entities([("doc1", _bk("Л1")), ("doc2", _bk("Л1")), ("doc3", _bk("Л2-опечатка"))])
    assert len(rows) == 1
    row = rows[0]
    assert row.attributes["license_number"] == "Л1"  # большинством голосов (2 из 3)
    assert row.source_count == 3
    assert any("license_number" in c for c in row.conflicts)


def test_merge_unions_praised_for_across_sources_without_duplicates():
    b1 = CatalogExtractionBatch(entities=[CatalogEntityDraft(brand="BK", praised_for=["бонусы", "надёжность"])])
    b2 = CatalogExtractionBatch(entities=[CatalogEntityDraft(brand="BK", praised_for=["бонусы", "коэффициенты"])])
    rows = merge_catalog_entities([("doc1", b1), ("doc2", b2)])
    assert set(rows[0].praised_for) == {"бонусы", "надёжность", "коэффициенты"}


def test_merge_sorts_by_source_count_desc_then_brand():
    b1 = CatalogExtractionBatch(entities=[CatalogEntityDraft(brand="Zeta"), CatalogEntityDraft(brand="Alpha")])
    b2 = CatalogExtractionBatch(entities=[CatalogEntityDraft(brand="Alpha")])
    rows = merge_catalog_entities([("doc1", b1), ("doc2", b2)])
    assert [r.brand for r in rows] == ["Alpha", "Zeta"]


def test_merge_ignores_empty_brand_names():
    b1 = CatalogExtractionBatch(entities=[CatalogEntityDraft(brand="   ")])
    assert merge_catalog_entities([("doc1", b1)]) == []


def test_catalog_rows_to_key_facts_formats_arbitrary_attributes():
    rows = [
        CatalogRow(
            brand="Winline", attributes={"license_number": "Л001", "official_domain": "winline.ru"},
            praised_for=["надёжность"], source_count=3, confident=True,
        ),
    ]
    facts = catalog_rows_to_key_facts(rows)
    assert len(facts) == 1
    f = facts[0]
    assert f.startswith("Winline:")
    for expected in ("license_number: Л001", "official_domain: winline.ru", "надёжность", "источников: 3"):
        assert expected in f


def test_catalog_rows_to_key_facts_confident_only_and_limit():
    rows = [
        CatalogRow(brand="A", source_count=2, confident=True),
        CatalogRow(brand="B", source_count=1, confident=False),
        CatalogRow(brand="C", source_count=3, confident=True),
    ]
    only_confident = catalog_rows_to_key_facts(rows, confident_only=True)
    assert len(only_confident) == 2
    assert all("B:" not in f for f in only_confident)

    limited = catalog_rows_to_key_facts(rows, limit=1)
    assert len(limited) == 1


def test_build_user_content_carries_attribute_hints_and_wraps_body_as_untrusted():
    content = build_user_content(
        body_text="некий текст страницы", source_name="doc1.html",
        target_category="легальные букмекерские конторы России",
        attribute_hints=["license_number", "cupis"],
    )
    assert "license_number, cupis" in content
    assert "легальные букмекерские конторы России" in content
    assert "некий текст страницы" in content


def test_build_user_content_without_hints_says_so_explicitly():
    content = build_user_content(
        body_text="текст", source_name="doc1", target_category="cat", attribute_hints=[],
    )
    assert "конкретных атрибутов не задано" in content


def test_stub_client_returns_configured_batch_by_source_name():
    batch = CatalogExtractionBatch(entities=[CatalogEntityDraft(brand="X")])
    client = StubCatalogEntityExtractorClient(by_source_name={"doc1": batch})
    result = client.extract_entities(
        body_text="...", source_name="doc1", target_category="cat", attribute_hints=[], rules="r"
    )
    assert result.entities[0].brand == "X"

    empty = client.extract_entities(
        body_text="...", source_name="unknown_doc", target_category="cat", attribute_hints=[], rules="r"
    )
    assert empty.entities == []
