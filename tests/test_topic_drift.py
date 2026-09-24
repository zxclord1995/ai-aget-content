"""
Тесты agents/block_e/topic_drift.py — AS8 Topic Drift Penalty (SPEC legalbet-text,
план "Внедрение приёмов из legalbet-skill", пункт 1.4).
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_e import topic_drift as TD  # noqa: E402


@dataclass
class _FakePassage:
    h2_ref: str
    text: str


def test_no_drift_when_excluded_topics_empty():
    passages = [_FakePassage("H2-1", "Онлайн-казино и слоты — отдельная тема.")]
    report = TD.compute_topic_drift(passages, excluded_topics=[])
    assert report.drifted_headings == []
    assert report.total_blocks == 1
    assert report.is_ok


def test_flags_blocks_containing_excluded_topic_terms():
    passages = [
        _FakePassage("Фрибет бетбум", "Фрибет начисляется за регистрацию в БК."),
        _FakePassage("Казино и слоты", "В онлайн-казино доступны слоты и рулетка."),
    ]
    report = TD.compute_topic_drift(passages, excluded_topics=["казино", "слоты", "форекс"])
    assert report.drifted_headings == ["Казино и слоты"]
    assert report.total_blocks == 2
    assert report.drift_ratio == 0.5
    assert not report.is_ok  # 50% > 29%


def test_drift_ratio_at_or_below_29_percent_is_ok():
    passages = [_FakePassage(f"H2-{i}", "промокод фрибет регистрация") for i in range(10)]
    passages[0] = _FakePassage("H2-0", "здесь упомянут форекс мимоходом")
    report = TD.compute_topic_drift(passages, excluded_topics=["форекс"])
    assert report.drift_ratio == 0.1
    assert report.is_ok


def test_zero_blocks_does_not_divide_by_zero():
    report = TD.compute_topic_drift([], excluded_topics=["казино"])
    assert report.total_blocks == 0
    assert report.drift_ratio == 0.0
    assert report.is_ok


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-v"]))
