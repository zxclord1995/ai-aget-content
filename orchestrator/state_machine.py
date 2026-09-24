"""
State machine пайплайна A->B->C->D->E (ТЗ Этап 2).

Собирает воедино:
  - block-раннеры (в проде — агенты из /agents/block_*/, здесь — orchestrator/stub_agents.py)
  - orchestrator/gates.py — проверка блокирующего условия после каждого блока
  - orchestrator/retry_policy.py — что делать по результату гейта
  - orchestrator/artifact_store.py — версionированное хранилище артефактов
  - orchestrator/journal.py — журнал переходов (Postgres/in-memory)

Каждый раннер вызывается строго с артефактом предыдущего блока (ТЗ 2.3/2.4: "вход
агента — строго JSON-артефакт предыдущего блока... без общего контекста") — раннер
Блока C не видит ни NicheConfig, ни block_a, ни block_b, только block_b.

RETRY не требует отдельной "cascade"-логики: если гейт вернул retry_step, попадающий
в блок X, стейт-машина просто переустанавливает current_block=X и продолжает обычный
цикл вперёд — блоки после X пересоберутся заново на новых данных сами, естественным
ходом цикла.
"""

from __future__ import annotations

import inspect
import sys
from enum import Enum
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pydantic import BaseModel, ConfigDict

from schemas import block_a as A
from schemas import block_b as B
from schemas import block_c as C
from schemas import block_d as D
from schemas import block_e as E
from schemas.common import GateStatus, PipelineBlock

from orchestrator.artifact_store import ArtifactStore, InMemoryArtifactStore
from orchestrator.gates import GATES_BY_FROM_BLOCK
from orchestrator.journal import InMemoryTransitionJournal, TransitionJournal, TransitionRecord
from orchestrator.retry_policy import RetryDecision, RetryPolicy

# ---------------------------------------------------------------------------
# Типы раннеров — сигнатура фиксирует "вход строго из предыдущего блока"
# ---------------------------------------------------------------------------

BlockARunner = Callable[[str, "A.NicheConfig", int], "A.BlockAArtifact"]
BlockBRunner = Callable[[str, "A.BlockAArtifact", int], "B.BlockBArtifact"]
BlockCRunner = Callable[[str, "B.BlockBArtifact", int], "C.BlockCArtifact"]
BlockDRunner = Callable[[str, "C.BlockCArtifact", int], "D.BlockDArtifact"]
BlockERunner = Callable[[str, "D.BlockDArtifact", int], "E.BlockEArtifact"]


class PipelineRunStatus(str, Enum):
    READY = "ready"  # гейт E->publish пройден, страница готова к публикации (Этап 8)
    READY_BLOCKED = "ready_blocked"  # Human Gate (9.6b), ТЗ раздел 7
    ESCALATED = "escalated"  # лимит retry исчерпан для какого-то блока
    PAUSED = "paused"  # run() остановлен по stop_after_block — оператор просил именно эти блоки, не весь пайплайн


class PipelineRunResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page_slug: str
    status: PipelineRunStatus
    final_block: PipelineBlock
    revisions: dict[str, int]


class MaxIterationsExceeded(RuntimeError):
    """
    Защитный предохранитель, не бизнес-исключение: retry_policy математически
    ограничивает число RETRY на блок (max_retries_per_block), поэтому суммарное
    число итераций по всем 5 блокам конечно. Если этот предел всё равно превышен —
    это баг в gates.py/retry_policy.py (напр. retry_step указывает не туда), а не
    штатный гейт-фейл, поэтому здесь уместно исключение, а не GateResult.
    """


class StateMachine:
    def __init__(
        self,
        *,
        block_a_runner: BlockARunner,
        block_b_runner: BlockBRunner,
        block_c_runner: BlockCRunner,
        block_d_runner: BlockDRunner,
        block_e_runner: BlockERunner,
        artifact_store: ArtifactStore | None = None,
        journal: TransitionJournal | None = None,
        retry_policy: RetryPolicy | None = None,
        max_total_iterations: int = 100,
    ) -> None:
        self._runners: dict[PipelineBlock, Callable] = {
            PipelineBlock.A: block_a_runner,
            PipelineBlock.B: block_b_runner,
            PipelineBlock.C: block_c_runner,
            PipelineBlock.D: block_d_runner,
            PipelineBlock.E: block_e_runner,
        }
        self.artifact_store: ArtifactStore = artifact_store or InMemoryArtifactStore()
        self.journal: TransitionJournal = journal or InMemoryTransitionJournal()
        self.retry_policy = retry_policy or RetryPolicy()
        self._max_total_iterations = max_total_iterations

    def run(
        self, page_slug: str, niche_config: "A.NicheConfig", *, stop_after_block: PipelineBlock | None = None,
    ) -> PipelineRunResult:
        """
        stop_after_block (2026-09-25, по прямому запросу оператора — "сейчас
        нужно сделать только блоки A и B", не весь пайплайн до публикации):
        после того как ЭТОТ блок реально пройдёт свой гейт (ADVANCE, не RETRY/
        ESCALATE/HUMAN_REVIEW), run() останавливается и возвращает PAUSED, не
        трогая следующий блок вообще — ни одного вызова раннера/LLM на нём.
        None (по умолчанию) — прежнее поведение, до конца пайплайна, полностью
        обратная совместимость с существующими вызовами/тестами.
        """
        current_block = PipelineBlock.A
        retry_counts: dict[PipelineBlock, int] = {}
        revisions: dict[PipelineBlock, int] = {}
        artifacts: dict[PipelineBlock, object] = {}
        # Не None только когда текущая итерация — RETRY именно current_block (не
        # первый визит блока после ADVANCE и не RETRY, откатившийся В ДРУГОЙ, более
        # ранний блок при первом заходе туда) — см. докстринг _run_block.
        pending_retry_scope: list[str] | None = None
        is_retry_of_current = False

        for iteration in range(1, self._max_total_iterations + 1):
            revision = revisions.get(current_block, 0) + 1
            previous_artifact = artifacts.get(current_block) if is_retry_of_current else None
            artifact = self._run_block(
                current_block, page_slug, niche_config, artifacts, revision,
                previous_artifact=previous_artifact,
                retry_scope=pending_retry_scope if is_retry_of_current else None,
            )

            self.artifact_store.save(page_slug, current_block, revision, artifact.model_dump(mode="json"))
            revisions[current_block] = revision
            artifacts[current_block] = artifact

            gate_fn = GATES_BY_FROM_BLOCK[current_block]
            gate_result = gate_fn(artifact)
            plan = self.retry_policy.decide(current_block, gate_result, retry_counts)

            self.journal.record(
                TransitionRecord(
                    page_slug=page_slug,
                    from_block=current_block,
                    to_block=plan.target_block,
                    gate_name=gate_result.gate_name,
                    gate_status=gate_result.status,
                    retry_decision=plan.decision,
                    attempt_number=plan.attempt_number,
                    reason=plan.reason,
                    warnings=gate_result.warnings,
                    artifact_revision=revision,
                )
            )

            if plan.decision == RetryDecision.ADVANCE:
                if plan.target_block is None:
                    return PipelineRunResult(
                        page_slug=page_slug, status=PipelineRunStatus.READY,
                        final_block=current_block,
                        revisions={b.value: r for b, r in revisions.items()},
                    )
                if stop_after_block is not None and current_block == stop_after_block:
                    return PipelineRunResult(
                        page_slug=page_slug, status=PipelineRunStatus.PAUSED,
                        final_block=current_block,
                        revisions={b.value: r for b, r in revisions.items()},
                    )
                current_block = plan.target_block
                is_retry_of_current = False
                pending_retry_scope = None
                continue

            if plan.decision == RetryDecision.RETRY:
                retry_counts[plan.target_block] = plan.attempt_number
                current_block = plan.target_block
                is_retry_of_current = True
                pending_retry_scope = plan.retry_scope
                continue

            if plan.decision == RetryDecision.HUMAN_REVIEW:
                return PipelineRunResult(
                    page_slug=page_slug, status=PipelineRunStatus.READY_BLOCKED,
                    final_block=current_block,
                    revisions={b.value: r for b, r in revisions.items()},
                )

            if plan.decision == RetryDecision.ESCALATE:
                return PipelineRunResult(
                    page_slug=page_slug, status=PipelineRunStatus.ESCALATED,
                    final_block=plan.target_block or current_block,
                    revisions={b.value: r for b, r in revisions.items()},
                )

        raise MaxIterationsExceeded(
            f"Пайплайн для {page_slug!r} не завершился за {self._max_total_iterations} итераций"
        )

    def _run_block(
        self,
        block: PipelineBlock,
        page_slug: str,
        niche_config: "A.NicheConfig",
        artifacts: dict[PipelineBlock, object],
        revision: int,
        *,
        previous_artifact: object | None = None,
        retry_scope: list[str] | None = None,
    ):
        """
        previous_artifact/retry_scope — не None только при RETRY этого же блока
        (см. run(): is_retry_of_current). Раннер получает их ТОЛЬКО если сам их
        объявляет в сигнатуре (проверка через inspect.signature) — так раннеры,
        которые не умеют частичную перегенерацию (стабы в тестах, исторические
        run_end_to_end_*.py скрипты), продолжают вызываться ровно как раньше, без
        изменения поведения. Раннер, который умеет (см. orchestrator/production_agents.py
        block_d_runner), может перегенерировать только элементы из retry_scope и
        переиспользовать остальное из previous_artifact — вместо полной пересборки
        блока на каждый ретрай (см. GateResult.retry_scope docstring — почему это
        не всегда возможно, и обсуждение с оператором, из-за которого добавлено:
        Block D раньше пересобирал ВСЕ триплеты страницы даже когда Hallucination
        Audit находил проблему в одном-двух пассажах).
        """
        runner = self._runners[block]
        try:
            accepted_params = inspect.signature(runner).parameters
        except (TypeError, ValueError):
            accepted_params = {}
        extra_kwargs: dict[str, object] = {}
        if "previous_artifact" in accepted_params:
            extra_kwargs["previous_artifact"] = previous_artifact
        if "retry_scope" in accepted_params:
            extra_kwargs["retry_scope"] = retry_scope

        if block == PipelineBlock.A:
            return runner(page_slug, niche_config, revision, **extra_kwargs)
        if block == PipelineBlock.B:
            return runner(page_slug, artifacts[PipelineBlock.A], revision, **extra_kwargs)
        if block == PipelineBlock.C:
            return runner(page_slug, artifacts[PipelineBlock.B], revision, **extra_kwargs)
        if block == PipelineBlock.D:
            return runner(page_slug, artifacts[PipelineBlock.C], revision, **extra_kwargs)
        if block == PipelineBlock.E:
            return runner(page_slug, artifacts[PipelineBlock.D], revision, **extra_kwargs)
        raise ValueError(f"Неизвестный блок {block!r}")
