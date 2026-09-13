"""
Тест Этапа 9 ТЗ: сквозной прогон A->B->C->D->E->publish на реальной странице
BetBoom (scripts/run_end_to_end_betboom.py). См. докстринг этого скрипта для
честной оговорки про референс-кейс /freebet/15000/ (мастер-промпт, Часть 7) —
это аудит уже опубликованной страницы без сырых файлов, не кейс генерации с нуля,
поэтому здесь используется реальная страница, для которой сырые файлы РЕАЛЬНО есть.

Ожидаемый результат ЗАФИКСИРОВАН осознанно, а не "должен быть зелёным любой ценой":
блоки A-D проходят гейты на реальных данных, Блок E ЗАКОНОМЕРНО не проходит —
Stub-контент (несколько коротких предложений на H2) реально покрывает лишь малую
долю из 64 реальных GSC-вершин страницы (vertex_audit missing >>5%), и это ПРАВИЛЬНОЕ
поведение гейта 5.1i/5.1g, а не баг: контент такой глубины, какую пишет Stub без
живого LLM-вызова, не должен считаться готовым к публикации. Настоящее прохождение
Блока E реальными данными требует реального ANTHROPIC_API_KEY (LLM-генерация текста
достаточного объёма/охвата) — недоступно в этой среде, см. докстринг скрипта.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.run_end_to_end_betboom import (  # noqa: E402
    run_full_pipeline, GSC_EXPORT, SERP_EXPORT, COMPETITOR_PAGE,
)
from orchestrator.gates import GateStatus  # noqa: E402
from integrations.publish_pipeline import PublicationOutcome  # noqa: E402

REAL_FILES_AVAILABLE = GSC_EXPORT.exists() and SERP_EXPORT.exists() and COMPETITOR_PAGE.exists()
pytestmark = pytest.mark.skipif(not REAL_FILES_AVAILABLE, reason="Реальные файлы проекта отсутствуют в этом окружении")


def test_end_to_end_pipeline_runs_all_blocks_without_crashing_on_real_data():
    report = run_full_pipeline()
    for block in ["block_a", "block_b", "block_c", "block_d", "block_e"]:
        assert block in report
        assert "gate_status" in report[block]


def test_end_to_end_blocks_a_through_d_pass_on_real_data():
    report = run_full_pipeline()
    assert report["block_a"]["gate_status"] == GateStatus.PASSED.value
    assert report["block_b"]["gate_status"] == GateStatus.PASSED.value
    assert report["block_c"]["gate_status"] == GateStatus.PASSED.value
    assert report["block_d"]["gate_status"] == GateStatus.PASSED.value
    assert report["block_d"]["unverified"] == 0
    assert report["block_d"]["is_implicit"] is False


def test_end_to_end_block_e_correctly_rejects_thin_stub_content():
    """
    Реальный (не сфабрикованный) результат: Stub-текст глубиной в 1-2 предложения
    на H2 не может покрыть 64 реальные GSC-вершины страницы -> vertex_audit честно
    ловит это и блокирует публикацию. Тест фиксирует ЭТОТ результат как ожидаемый,
    а не пытается его обойти — иначе гейт был бы бутафорским.
    """
    report = run_full_pipeline()
    assert report["block_e"]["gate_status"] == GateStatus.FAILED.value
    assert report["block_e"]["vertex_audit_missing_pct"] > 5.0
    assert report["publication"]["outcome"] == PublicationOutcome.NOT_READY.value
    assert report["publication"]["cms_calls"] == []


def test_end_to_end_artifacts_round_trip_through_json():
    """Каждый промежуточный артефакт (даже при финальном FAILED) валиден сам по себе."""
    report = run_full_pipeline()
    artifacts = report["artifacts"]
    for name, artifact in artifacts.items():
        dumped = artifact.model_dump(mode="json")
        reloaded = type(artifact).model_validate(dumped)
        assert reloaded.meta.page_slug == "/bk/betboom/promokod/", name


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
