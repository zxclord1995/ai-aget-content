"""
Пайплайн Блока E: block_a+block_b+block_c+block_d -> aggregator.py -> gate E->publish
-> публикационный статус + Human Gate.

Правило 5.1c / ТЗ раздел 7: факт высокого риска без верификации (9.6b) — точечный
Human Gate на КОНКРЕТНЫЙ факт, не блокировка всей страницы навсегда. Статус
BLOCKED_HUMAN_REVIEW от gate_e_to_publish не откатывает пайплайн на предыдущий
блок (в отличие от FAILED) — переводит артефакт в ready_blocked с заполненным
human_gate.blocking_fact_refs, ждущим ручной верификации.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import aggregator as aggregator_mod

from schemas import block_e as E
from schemas.common import GateStatus

from orchestrator import gates as gates_mod


def run_block_e(**kwargs) -> tuple["E.BlockEArtifact", "gates_mod.GateResult"]:
    artifact = aggregator_mod.build_block_e_artifact(**kwargs)
    gate_result = gates_mod.gate_e_to_publish(artifact)

    if gate_result.status == GateStatus.PASSED:
        artifact = artifact.model_copy(update={"publication_status": E.PublicationStatus.READY})
    elif gate_result.status == GateStatus.BLOCKED_HUMAN_REVIEW:
        blocking_refs = [f.fact for f in artifact.blocking_consensus_facts]
        artifact = artifact.model_copy(update={
            "publication_status": E.PublicationStatus.READY_BLOCKED,
            "human_gate": E.HumanGate(
                status=E.HumanGateStatus.PENDING_VERIFICATION, blocking_fact_refs=blocking_refs,
            ),
        })
    # FAILED -> артефакт остаётся DRAFT (значение по умолчанию схемы); retry_policy.py
    # решает, откатывать ли на retry_step из gate_result — не этот модуль.

    return artifact, gate_result
