"""
Тесты agents/block_a/classifier_agent.py::_magnitude_block — П2 SPEC
legalbet-text (план "Внедрение приёмов из legalbet-skill", пункт 2.1). Только
чистая функция построения промпт-блока — сами LLM-клиенты не вызываются здесь
(см. tests/test_block_a_pipeline.py::test_highlight_magnitudes_from_classify_
axes_land_in_a10_bold_families для сквозной проверки через StubClassifierClient).
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "agents" / "block_a") not in sys.path:
    sys.path.insert(0, str(_ROOT / "agents" / "block_a"))

import classifier_agent as CA  # noqa: E402


def test_magnitude_block_empty_for_none_or_empty_bold_terms():
    assert CA._magnitude_block(None) == ""
    assert CA._magnitude_block([]) == ""


def test_magnitude_block_lists_all_five_magnitudes_and_terms():
    block = CA._magnitude_block(["промокод бетбум", "10000 рублей"])
    assert "fact" in block and "freshness" in block and "action" in block
    assert "intent" in block and "tech_link" in block
    assert "промокод бетбум" in block
    assert "10000 рублей" in block


def test_axis_grouping_batch_highlight_magnitudes_defaults_empty():
    batch = CA.AxisGroupingBatch(axes=[])
    assert batch.highlight_magnitudes == []


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-v"]))
