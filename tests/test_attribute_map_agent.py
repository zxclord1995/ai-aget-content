"""
Юнит-тесты attribute_map_agent.py (A.12 / правило 3.12) в изоляции — без реальных
файлов проекта, поэтому идут в любом окружении (в отличие от test_block_a_pipeline).

Проверяют контракт, а не качество LLM-вывода:
  - stub-клиент не ходит в сеть и фиксирует вызовы;
  - to_schema_rows схлопывает дубли по классу и отбрасывает пустой value;
  - результат агента конвертируется в валидную schemas.block_a.BlockA12AttributeMap;
  - срез правил, который получает модель, реально содержит раздел 3.12.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "agents" / "block_a") not in sys.path:
    sys.path.insert(0, str(_ROOT / "agents" / "block_a"))

import attribute_map_agent as AMA  # noqa: E402

from schemas import block_a as A  # noqa: E402


def test_rules_slice_contains_attribute_map_section():
    rules = AMA.load_rules_slice()
    assert "3.12" in rules
    assert "11 классов" in rules or "11 клас" in rules


def test_stub_client_records_calls_without_network():
    stub = AMA.StubAttributeMapClient()
    out = stub.build_attribute_map(
        target_query="промокод бетбум", niche_context="ctx", pfs_rows=[],
        competitor_excerpts=[], gap_headings=[], foreign_codes=[], rules="rules",
    )
    assert stub.calls == ["build_attribute_map"]
    assert isinstance(out, AMA.AttributeMapResult)


def test_to_schema_rows_collapses_duplicate_class_keeps_first():
    result = AMA.AttributeMapResult(
        rows=[
            AMA.AttributeMapRowOut(attribute_class=4, value="15 000 ₽", source_kind="official_pfs", source="PFS: сумма"),
            AMA.AttributeMapRowOut(attribute_class=4, value="20 000 ₽", source_kind="competitor_consensus", source="консенсус: a, b"),
        ]
    )
    rows = AMA.to_schema_rows(result)
    assert len(rows) == 1
    assert rows[0]["value"] == "15 000 ₽"
    assert rows[0]["source"].startswith("official_pfs | ")


def test_to_schema_rows_drops_blank_value():
    result = AMA.AttributeMapResult(
        rows=[
            AMA.AttributeMapRowOut(attribute_class=1, value="фрибет", source_kind="official_pfs", source="PFS: тип"),
            AMA.AttributeMapRowOut(attribute_class=5, value="   ", source_kind="official_pfs", source="PFS: срок"),
        ]
    )
    rows = AMA.to_schema_rows(result)
    assert [r["attribute_class"] for r in rows] == [1]


def test_to_schema_rows_output_validates_as_block_a12_schema():
    result = AMA.AttributeMapResult(
        rows=[
            AMA.AttributeMapRowOut(attribute_class=i, value=f"v{i}", source_kind="official_pfs", source="PFS")
            for i in range(1, 12)
        ]
    )
    rows = AMA.to_schema_rows(result)
    model = A.BlockA12AttributeMap(rows=[A.AttributeMapRow(**r) for r in rows])
    assert len(model.rows) == 11
    assert model.classes_present == {A.AttributeClass(i) for i in range(1, 12)}


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
