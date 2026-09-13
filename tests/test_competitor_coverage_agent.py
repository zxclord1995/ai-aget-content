"""
Юнит-тесты agents/block_c/competitor_coverage_agent.py — один LLM-вызов на
страницу, разбор «как тему кроют конкуренты». Без сети: контракт и рендер брифа.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
for p in (_ROOT, _ROOT / "agents" / "block_c"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import competitor_coverage_agent as CCA  # noqa: E402


def test_rules_slice_nonempty_and_lists_formats():
    rules = CCA.load_rules_slice()
    assert "procedure" in rules and "options_list" in rules
    assert "4-5 слов" in rules  # запрет на дословные фрагменты


def test_stub_records_calls_and_normalizes_bad_format():
    stub = CCA.StubCompetitorCoverageClient(result=CCA.CoverageAnalysisResult(items=[
        CCA.CoverageItem(heading="H1", format="numbered_steps"),   # синоним -> narrative
        CCA.CoverageItem(heading="H2", format="procedure"),        # валиден
    ]))
    out = stub.analyze_coverage(outline=[{"heading": "H1"}], competitors=[], rules="r")
    assert stub.calls == ["analyze_coverage"]
    assert out.items[0].format == "narrative"
    assert out.items[1].format == "procedure"


def test_result_json_roundtrips():
    r = CCA.CoverageAnalysisResult(items=[CCA.CoverageItem(
        heading="Как получить промокод", competitors_covering=3, leads_with="код + сумма в первой фразе",
        format="procedure", concrete_facts=["поле «У меня есть промокод»", "идентификация ЦУПИС"],
        gaps_they_miss=["срок активации кода"], tone="прямой, 2-е лицо", approx_word_count=95,
    )])
    dumped = r.model_dump(mode="json")
    assert CCA.CoverageAnalysisResult.model_validate(dumped).items[0].approx_word_count == 95


def test_render_coverage_brief_covered():
    brief = CCA.render_coverage_brief({
        "competitors_covering": 3, "leads_with": "код + сумма в первой фразе", "format": "procedure",
        "tone": "прямой, 2-е лицо", "approx_word_count": 95,
        "concrete_facts": ["поле «У меня есть промокод»", "идентификация ЦУПИС"],
        "gaps_they_miss": ["срок активации кода"],
    })
    assert "покрывают 3" in brief
    assert "доминирующий формат: procedure" in brief
    assert "Конкретика у конкурентов:" in brief and "ЦУПИС" in brief
    assert "Чего у них нет" in brief and "срок активации" in brief


def test_render_coverage_brief_not_covered_flags_first_mover():
    brief = CCA.render_coverage_brief({"competitors_covering": 0, "gaps_they_miss": ["налоги с выигрыша"]})
    assert "не раскрывают" in brief and "налоги с выигрыша" in brief


def test_render_coverage_brief_empty_item():
    assert CCA.render_coverage_brief({}) == ""
    assert CCA.render_coverage_brief(None) == ""


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
