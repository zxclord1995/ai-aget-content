"""
Retry-логика поверх результатов гейтов (orchestrator/gates.py).

ТЗ 2.1: "Откат назад (retry_to_step) — обязательная часть машины состояний, а не
аварийный код. Гейт-фейл — штатный сценарий, не exception."

RetryPolicy — чистая функция от (GateResult, история попыток) -> RetryPlan. Не хранит
состояние сама — счётчики попыток per-блок хранит и передаёт state_machine.py (там же
живёт журнал, из которого эти счётчики в принципе восстанавливаются после рестарта).

4 исхода:
  - ADVANCE       — гейт прошёл, переходим к следующему блоку.
  - RETRY         — гейт не прошёл, откатываемся к блоку retry_step, лимит не исчерпан.
  - ESCALATE      — гейт не проходит уже max_retries раз подряд для одного блока —
                    останавливаем автоматический цикл, это не "долго перегенерировать",
                    а сигнал, что данные/агент этого блока сломаны и нужен человек.
  - HUMAN_REVIEW  — гейт вернул BLOCKED_HUMAN_REVIEW (правило 9.6b) — точечная ручная
                    проверка конкретного факта, НЕ откат на предыдущий блок (ТЗ раздел 7).
"""

from __future__ import annotations

import sys
from pathlib import Path
from enum import Enum

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pydantic import BaseModel, ConfigDict, Field

from schemas.common import GateStatus, PipelineBlock
from orchestrator.gates import GateResult, step_to_block

# Следующий блок пайплайна после успешного гейта (ТЗ раздел 2.1: A->B->C->D->E->publish).
NEXT_BLOCK: dict[PipelineBlock, PipelineBlock | None] = {
    PipelineBlock.A: PipelineBlock.B,
    PipelineBlock.B: PipelineBlock.C,
    PipelineBlock.C: PipelineBlock.D,
    PipelineBlock.D: PipelineBlock.E,
    PipelineBlock.E: None,  # PASSED на E->publish означает готовность к публикации
}


class RetryDecision(str, Enum):
    ADVANCE = "advance"
    RETRY = "retry"
    ESCALATE = "escalate"
    HUMAN_REVIEW = "human_review"


class RetryPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: RetryDecision
    target_block: PipelineBlock | None = Field(
        None, description="Куда переходим: следующий блок (ADVANCE) или блок отката (RETRY/ESCALATE)"
    )
    retry_step: int | None = None
    attempt_number: int = Field(0, description="Номер попытки для target_block после этого решения")
    reason: str
    retry_scope: list[str] | None = Field(
        None,
        description="Пробрасывается из GateResult.retry_scope без изменений — см. её докстринг.",
    )


class RetryPolicy:
    # Снижено с 3 до 2 (2026-09-20, по прямому запросу оператора): на стыках
    # B->C и C->D 3 попытки на блок при жёстких гейтах на формальные мелочи
    # (см. orchestrator/gates.py ENFORCE_*) на практике означали "гоняться по
    # кругу, пока не кончатся токены/время" — реального шанса пройти гейт с
    # третьей попытки не больше, чем со второй, если причина систематическая
    # (не разовая случайность LLM), а разовую случайность 2 попыток достаточно
    # покрывают. Если блок не проходит гейт за 2 попытки — это сигнал эскалации
    # человеку (ESCALATE), а не "попробовать ещё раз".
    def __init__(self, max_retries_per_block: int = 2) -> None:
        # 0 — легитимный режим (2026-09-21, по прямому запросу оператора: "не хочу
        # ретраи без моего присутствия, буду отсматривать и сам делать правки") —
        # ПЕРВЫЙ же провал гейта уходит в ESCALATE, ни одного автоматического
        # RETRY не происходит вообще. attempt=1 > max_retries_per_block=0 сразу
        # true в decide() ниже — не нужен отдельный код-путь под 0, только снятие
        # искусственного запрета.
        if max_retries_per_block < 0:
            raise ValueError("max_retries_per_block должен быть >= 0")
        self.max_retries_per_block = max_retries_per_block

    def decide(
        self,
        from_block: PipelineBlock,
        gate_result: GateResult,
        retry_counts: dict[PipelineBlock, int],
    ) -> RetryPlan:
        if gate_result.status == GateStatus.PASSED:
            return RetryPlan(
                decision=RetryDecision.ADVANCE,
                target_block=NEXT_BLOCK[from_block],
                reason=gate_result.reason,
            )

        if gate_result.status == GateStatus.BLOCKED_HUMAN_REVIEW:
            return RetryPlan(
                decision=RetryDecision.HUMAN_REVIEW,
                target_block=from_block,
                reason=gate_result.reason,
            )

        # FAILED
        if gate_result.retry_step is None:
            raise ValueError(f"GateResult со статусом FAILED обязан нести retry_step: {gate_result!r}")

        target_block = step_to_block(gate_result.retry_step)
        attempt = retry_counts.get(target_block, 0) + 1

        if attempt > self.max_retries_per_block:
            return RetryPlan(
                decision=RetryDecision.ESCALATE,
                target_block=target_block,
                retry_step=gate_result.retry_step,
                attempt_number=attempt,
                reason=(
                    f"Превышен лимит попыток ({self.max_retries_per_block}) для блока "
                    f"{target_block.value}. Последняя причина: {gate_result.reason}"
                ),
            )

        return RetryPlan(
            decision=RetryDecision.RETRY,
            target_block=target_block,
            retry_step=gate_result.retry_step,
            attempt_number=attempt,
            reason=gate_result.reason,
            retry_scope=gate_result.retry_scope,
        )
