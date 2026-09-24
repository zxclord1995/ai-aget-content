"""
Тесты Этапа 2 ТЗ: гейты (orchestrator/gates.py), retry-политика
(orchestrator/retry_policy.py) и state machine (orchestrator/state_machine.py) на
заглушках-агентах (orchestrator/stub_agents.py).

Запуск: cd "AI agent content" && python3 -m pytest tests/ -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from schemas import block_a as A
from schemas import block_b as B
from schemas import block_c as C
from schemas import block_d as D
from schemas import block_e as E
from schemas.common import GateStatus, PipelineBlock

from orchestrator import gates as G
from orchestrator import stub_agents as S
from orchestrator.artifact_store import InMemoryArtifactStore
from orchestrator.journal import InMemoryTransitionJournal
from orchestrator.retry_policy import RetryDecision, RetryPolicy
from orchestrator.state_machine import PipelineRunStatus, StateMachine


def make_niche_config(query: str = "промокод бетбум") -> A.NicheConfig:
    return A.NicheConfig(
        entity_frame=A.EntityFrameConfig(
            main_entity="промокод BetBoom", entity_type="продукт",
            trigger="поиск промокода перед регистрацией", context="YMYL-ниша беттинга",
        ),
        niche=A.NicheMeta(vertical="беттинг", is_ymyl=True),
        target=A.TargetConfig(target_query=query, url_slug="/bk/betboom/promokod/"),
        inputs_available=A.InputsAvailable(
            gsc_export=True, serp_highlights=True, competitors_list=True, wordstat_export=False
        ),
    )


# ---------------------------------------------------------------------------
# Гейты по отдельности — happy path через стабы уже проверен в предыдущем прогоне;
# здесь фокус на FAILED/BLOCKED_HUMAN_REVIEW ветках.
# ---------------------------------------------------------------------------


def test_gate_a_to_b_fails_on_missing_morph_group():
    niche_config = make_niche_config()
    artifact = A.BlockAArtifact(
        meta=A.ArtifactMeta(page_slug="/x/", block=PipelineBlock.A),
        niche_config=niche_config,
        pivot_decision=A.PivotDecision(
            needs_own_page=True,
            fanout_axes=[A.FanOutAxisEntry(axis_type=A.FanOutAxisType.DEFINITIONAL, reformulation="x")],
        ),
        a1_gsc_axes=A.FlexibleSection(
            available=True, source="gsc",
            data={"axes": [{"axis_name": "no_morph", "impr_pct": 5.0, "morph_groups": []}]},
        ),
    )
    result = G.gate_a_to_b(artifact)
    assert result.status == GateStatus.FAILED
    assert result.retry_step == 5
    assert "no_morph" in result.reason


def test_gate_a_to_b_passes_when_gsc_unavailable():
    niche_config = make_niche_config()
    artifact = A.BlockAArtifact(
        meta=A.ArtifactMeta(page_slug="/x/", block=PipelineBlock.A),
        niche_config=niche_config,
        pivot_decision=A.PivotDecision(
            needs_own_page=True,
            fanout_axes=[A.FanOutAxisEntry(axis_type=A.FanOutAxisType.DEFINITIONAL, reformulation="x")],
        ),
        # a1_gsc_axes не задан -> available=False по умолчанию
    )
    result = G.gate_a_to_b(artifact)
    assert result.status == GateStatus.PASSED
    assert result.warnings


def test_gate_b_to_c_warns_not_blocks_on_low_sic_coverage():
    """Ф3 SIC (2.2, план внедрения legalbet-skill): непроверенный на когорте
    heuristic-гейт — warning, не блокер (см. Ф28/AS8 в Фазе 1)."""
    block_a = S.stub_agent_a("/x/", make_niche_config())
    block_b = S.stub_agent_b("/x/", block_a)
    block_b = block_b.model_copy(update={
        "subintent_coverage": B.SubintentCoverage(
            core_total=2, core_closed=1, peripheral_total=1, peripheral_closed=0,
            uncovered_core_phrasings=["нужен ли депозит"],
        ),
    })
    result = G.gate_b_to_c(block_b)
    assert result.status == GateStatus.PASSED
    assert any("SIC" in w for w in result.warnings)


def test_gate_d_to_e_fails_on_implicit_entity():
    artifact = D.BlockDArtifact(
        meta=D.ArtifactMeta(page_slug="/x/", block=PipelineBlock.D),
        triplets=[
            D.TripletRow(
                index=1, subject="X", canonical_entity="X", predicate="является", object="Y",
                triplet_type=D.TripletType.DEFINITION, ps=5, entity_confidence=5, mention_confidence=5,
                status=D.TripletStatus.SUPPORTING, sentiment_polarity=D.SentimentPolarity.NEUTRAL,
                ud_pattern="nsubj", heading_path="H2-1", best_realization_form="X - Y",
            )
        ],
        page_roles=D.PageRoles(entity_ref="X", is_implicit=True),
    )
    result = G.gate_d_to_e(artifact)
    assert result.status == GateStatus.FAILED
    assert result.retry_step == 8


def test_gate_e_to_publish_warns_not_blocks_on_title_h2_misalignment_ф28():
    """Ф28 (SPEC legalbet-text, 1.3): непроверенный на когорте heuristic-гейт —
    warning, не блокер (см. gates.py комментарий про V2-V4 в gate_b_to_c)."""
    artifact = S.stub_agent_e("/x/", S.stub_agent_d("/x/", S.stub_agent_c("/x/", S.stub_agent_b("/x/", S.stub_agent_a("/x/", make_niche_config())))))
    artifact = artifact.model_copy(update={
        "title_alignment": E.TitleAlignmentCheck(
            narrowing_markers=["уникальный"], uncovered_markers=["уникальный"],
        ),
    })
    result = G.gate_e_to_publish(artifact)
    assert result.status == GateStatus.PASSED
    assert any("Ф28" in w for w in result.warnings)


def test_gate_e_to_publish_fails_on_internal_consistency_ф27():
    """Ф27 (SPEC legalbet-text, 1.2): непустой internal_consistency блокирует
    публикацию и откатывает на Block C (шаг 8), без точечного retry_scope —
    find_inconsistent_counts не даёт привязки к конкретному заголовку."""
    artifact = S.stub_agent_e("/x/", S.stub_agent_d("/x/", S.stub_agent_c("/x/", S.stub_agent_b("/x/", S.stub_agent_a("/x/", make_niche_config())))))
    artifact = artifact.model_copy(update={
        "internal_consistency": [
            "'букмекеров': разные числа в разных местах страницы — ['13', '17']",
        ],
    })
    result = G.gate_e_to_publish(artifact)
    assert result.status == GateStatus.FAILED
    assert result.retry_step == 8
    assert "Ф27" in result.reason
    assert result.retry_scope is None


def test_gate_e_to_publish_returns_human_review_not_retry():
    artifact = S.stub_agent_e("/x/", S.stub_agent_d("/x/", S.stub_agent_c("/x/", S.stub_agent_b("/x/", S.stub_agent_a("/x/", make_niche_config())))))
    artifact = artifact.model_copy(
        update={
            "consensus_check": E.ConsensusCheck(
                rows=[
                    E.ConsensusCheckRow(
                        fact="Минимальный коэффициент 1.50", occurrences_in_top10=1,
                        verdict=E.ConsensusVerdict.PARTIAL_CONSENSUS, risk_level=E.ConsensusRiskLevel.HIGH,
                        action="Верифицировать перед публикацией", verified=False,
                    )
                ]
            )
        }
    )
    result = G.gate_e_to_publish(artifact)
    assert result.status == GateStatus.BLOCKED_HUMAN_REVIEW
    assert result.retry_step is None  # это не retry, это точечная ручная проверка (ТЗ раздел 7)


# ---------------------------------------------------------------------------
# RetryPolicy
# ---------------------------------------------------------------------------


def test_retry_policy_advance_on_pass():
    policy = RetryPolicy(max_retries_per_block=3)
    gate_result = G.GateResult(gate_name="A->B", status=GateStatus.PASSED, reason="ok")
    plan = policy.decide(PipelineBlock.A, gate_result, {})
    assert plan.decision == RetryDecision.ADVANCE
    assert plan.target_block == PipelineBlock.B


def test_retry_policy_escalates_after_limit():
    policy = RetryPolicy(max_retries_per_block=2)
    gate_result = G.GateResult(gate_name="C->D", status=GateStatus.FAILED, retry_step=9, reason="score low")

    plan1 = policy.decide(PipelineBlock.C, gate_result, {})
    assert plan1.decision == RetryDecision.RETRY and plan1.attempt_number == 1

    plan2 = policy.decide(PipelineBlock.C, gate_result, {PipelineBlock.C: plan1.attempt_number})
    assert plan2.decision == RetryDecision.RETRY and plan2.attempt_number == 2

    plan3 = policy.decide(PipelineBlock.C, gate_result, {PipelineBlock.C: plan2.attempt_number})
    assert plan3.decision == RetryDecision.ESCALATE
    assert plan3.attempt_number == 3


def test_retry_policy_max_retries_zero_escalates_immediately():
    """
    max_retries_per_block=0 (2026-09-21, по запросу оператора: "не хочу ретраи без
    моего присутствия, буду отсматривать и сам делать правки") — ПЕРВЫЙ же провал
    гейта уходит в ESCALATE, ни одного автоматического RETRY.
    """
    policy = RetryPolicy(max_retries_per_block=0)
    gate_result = G.GateResult(gate_name="C->D", status=GateStatus.FAILED, retry_step=9, reason="2.15")

    plan = policy.decide(PipelineBlock.C, gate_result, {})
    assert plan.decision == RetryDecision.ESCALATE
    assert plan.attempt_number == 1


def test_retry_policy_human_review_is_not_retry():
    policy = RetryPolicy()
    gate_result = G.GateResult(gate_name="E->publish", status=GateStatus.BLOCKED_HUMAN_REVIEW, reason="9.6b")
    plan = policy.decide(PipelineBlock.E, gate_result, {})
    assert plan.decision == RetryDecision.HUMAN_REVIEW
    assert plan.target_block == PipelineBlock.E


# ---------------------------------------------------------------------------
# StateMachine — happy path
# ---------------------------------------------------------------------------


def test_state_machine_happy_path_reaches_ready():
    sm = StateMachine(
        block_a_runner=S.stub_agent_a,
        block_b_runner=S.stub_agent_b,
        block_c_runner=S.stub_agent_c,
        block_d_runner=S.stub_agent_d,
        block_e_runner=S.stub_agent_e,
    )
    result = sm.run("/bk/betboom/promokod/", make_niche_config())

    assert result.status == PipelineRunStatus.READY
    assert result.final_block == PipelineBlock.E
    assert result.revisions == {"A": 1, "B": 1, "C": 1, "D": 1, "E": 1}

    history = sm.journal.history("/bk/betboom/promokod/")
    assert [h.gate_name for h in history] == ["A->B", "B->C", "C->D", "D->E", "E->publish"]
    assert all(h.retry_decision == RetryDecision.ADVANCE for h in history)

    # Артефакты реально сохранены версионированно в store
    stored_a = sm.artifact_store.load_latest("/bk/betboom/promokod/", PipelineBlock.A)
    assert stored_a is not None and stored_a["meta"]["revision"] == 1


def test_state_machine_stop_after_block_halts_before_next_runner():
    """
    2026-09-25 (прямой запрос оператора — "сейчас нужно сделать только блоки
    A и B"): stop_after_block=B должен остановить run() СРАЗУ после того, как
    B пройдёт свой гейт (ADVANCE), не запуская block_c_runner вообще — не
    просто "не дойти до E", а буквально ни одного вызова раннера C.
    """
    calls: list[str] = []

    def _counting_runner(label: str, fn):
        def wrapper(*args, **kwargs):
            calls.append(label)
            return fn(*args, **kwargs)
        return wrapper

    sm = StateMachine(
        block_a_runner=_counting_runner("A", S.stub_agent_a),
        block_b_runner=_counting_runner("B", S.stub_agent_b),
        block_c_runner=_counting_runner("C", S.stub_agent_c),
        block_d_runner=_counting_runner("D", S.stub_agent_d),
        block_e_runner=_counting_runner("E", S.stub_agent_e),
    )
    result = sm.run("/bk/betboom/promokod/", make_niche_config(), stop_after_block=PipelineBlock.B)

    assert result.status == PipelineRunStatus.PAUSED
    assert result.final_block == PipelineBlock.B
    assert result.revisions == {"A": 1, "B": 1}
    assert calls == ["A", "B"]  # C/D/E ни разу не вызваны

    # Чекпойнты A и B реально на диске (in-memory store здесь, но тот же принцип) —
    # резюмируемый повторный sm.run() без stop_after_block продолжил бы с C.
    stored_b = sm.artifact_store.load_latest("/bk/betboom/promokod/", PipelineBlock.B)
    assert stored_b is not None and stored_b["meta"]["revision"] == 1


# ---------------------------------------------------------------------------
# StateMachine — retry path (Блок B один раз проваливает тест 1.5, потом чинится)
# ---------------------------------------------------------------------------


def _bad_stub_agent_b(page_slug: str, block_a: "A.BlockAArtifact", revision: int = 1) -> "B.BlockBArtifact":
    return B.BlockBArtifact(
        meta=B.ArtifactMeta(page_slug=page_slug, block=PipelineBlock.B, revision=revision),
        skeleton=[
            B.SkeletonRow(number=1, heading="Дубль H2"),
            B.SkeletonRow(number=2, heading="дубль h2"),  # дубль -> провалит тест 1.5
        ],
        validation=B.SkeletonMatrixValidation(
            v4_structural_balance=B.V4StructuralBalance(
                definitional_count=0, catalog_with_f7_table_count=0, procedural_count=0,
                conditional_count=0, keep_conversion_count=0, niche_differentiator_count=0,
            )
        ),
    )


def test_state_machine_retries_block_b_then_succeeds():
    flaky_b = S.FlakyStub(bad_factory=_bad_stub_agent_b, good_factory=S.stub_agent_b, fail_times=1)

    sm = StateMachine(
        block_a_runner=S.stub_agent_a,
        block_b_runner=flaky_b,
        block_c_runner=S.stub_agent_c,
        block_d_runner=S.stub_agent_d,
        block_e_runner=S.stub_agent_e,
    )
    result = sm.run("/bk/betboom/promokod/", make_niche_config())

    assert result.status == PipelineRunStatus.READY
    assert flaky_b.calls == 2  # 1 провальный + 1 успешный вызов
    assert result.revisions["B"] == 2  # вторая ревизия блока B прошла гейт

    history = sm.journal.history("/bk/betboom/promokod/")
    b_transitions = [h for h in history if h.from_block == PipelineBlock.B]
    assert [t.retry_decision for t in b_transitions] == [RetryDecision.RETRY, RetryDecision.ADVANCE]
    assert b_transitions[0].gate_status == GateStatus.FAILED


# ---------------------------------------------------------------------------
# StateMachine — escalation path (Блок C стабильно не проходит гейт)
# ---------------------------------------------------------------------------


def _always_bad_stub_agent_c(page_slug: str, block_b: "B.BlockBArtifact", revision: int = 1) -> "C.BlockCArtifact":
    good = S.stub_agent_c(page_slug, block_b, revision)
    broken_passage = good.passages[0].model_copy(
        update={
            "audit": good.passages[0].audit.model_copy(
                update={"snippet_sentence_score": C.SnippetSentenceScoreCheck(query_coverage=0.1, phrase_bonus=0.0)}
            )
        }
    )
    return good.model_copy(update={"passages": [broken_passage]})


def test_state_machine_escalates_after_max_retries(monkeypatch):
    # ENFORCE_SNIPPET_SENTENCE_SCORE=False по умолчанию с 2026-09-16 (см. gates.py)
    # — этот тест не про саму метрику, а про generic-эскалацию StateMachine после
    # исчерпания ретраев; включаем обратно только здесь, чтобы стабовый
    # "плохой" block_c реально проваливал гейт, как и было задумано тестом.
    monkeypatch.setattr(G, "ENFORCE_SNIPPET_SENTENCE_SCORE", True)
    sm = StateMachine(
        block_a_runner=S.stub_agent_a,
        block_b_runner=S.stub_agent_b,
        block_c_runner=_always_bad_stub_agent_c,
        block_d_runner=S.stub_agent_d,
        block_e_runner=S.stub_agent_e,
        retry_policy=RetryPolicy(max_retries_per_block=2),
    )
    result = sm.run("/bk/betboom/promokod/", make_niche_config())

    assert result.status == PipelineRunStatus.ESCALATED
    assert result.final_block == PipelineBlock.C
    assert result.revisions["C"] == 3  # 1 первичная попытка + 2 retry, третья эскалирует

    history = sm.journal.history("/bk/betboom/promokod/")
    c_decisions = [h.retry_decision for h in history if h.from_block == PipelineBlock.C]
    assert c_decisions == [RetryDecision.RETRY, RetryDecision.RETRY, RetryDecision.ESCALATE]


# ---------------------------------------------------------------------------
# StateMachine — Human Gate path (9.6b: факт высокого риска, не retry)
# ---------------------------------------------------------------------------


def _stub_agent_e_with_high_risk_fact(page_slug: str, block_d: "D.BlockDArtifact", revision: int = 1) -> "E.BlockEArtifact":
    good = S.stub_agent_e(page_slug, block_d, revision)
    return good.model_copy(
        update={
            "consensus_check": E.ConsensusCheck(
                rows=[
                    E.ConsensusCheckRow(
                        fact="Минимальный коэффициент ставки 1.50", occurrences_in_top10=1,
                        verdict=E.ConsensusVerdict.PARTIAL_CONSENSUS, risk_level=E.ConsensusRiskLevel.HIGH,
                        action="Верифицировать у партнёрского менеджера", verified=False,
                    )
                ]
            )
        }
    )


def test_state_machine_stops_at_human_gate_not_retry():
    sm = StateMachine(
        block_a_runner=S.stub_agent_a,
        block_b_runner=S.stub_agent_b,
        block_c_runner=S.stub_agent_c,
        block_d_runner=S.stub_agent_d,
        block_e_runner=_stub_agent_e_with_high_risk_fact,
    )
    result = sm.run("/bk/betboom/promokod/", make_niche_config())

    assert result.status == PipelineRunStatus.READY_BLOCKED
    assert result.final_block == PipelineBlock.E
    assert result.revisions["E"] == 1  # НЕ было повторных попыток — это не retry-сценарий

    history = sm.journal.history("/bk/betboom/promokod/")
    assert history[-1].gate_status == GateStatus.BLOCKED_HUMAN_REVIEW
    assert history[-1].retry_decision == RetryDecision.HUMAN_REVIEW
    assert history[-1].to_block == PipelineBlock.E  # остаёмся на E, не откатываемся


# ---------------------------------------------------------------------------
# StateMachine — точечный ретрай: previous_artifact/retry_scope прокидываются
# ТОЛЬКО раннеру, который сам их объявляет в сигнатуре (2026-09-17, по запросу
# оператора: "Block D жрёт лимиты, ретрай — это ПОЛНАЯ пересборка блока")
# ---------------------------------------------------------------------------


def test_state_machine_passes_retry_scope_and_previous_artifact_to_opted_in_runner():
    """
    _run_block инспектирует сигнатуру раннера (см. её докстринг) — раннер, который
    объявляет previous_artifact/retry_scope, получает их только на настоящем RETRY
    того же блока (не на первом визите, не когда откат пришёл из другого блока
    в ЭТОТ впервые). agents/block_d/pipeline.py использует их, чтобы не звать
    triplet_generator за пассажи вне retry_scope — здесь проверяем именно то, что
    state_machine доносит эти данные до раннера корректно, а не саму логику
    переиспользования (она в tests/test_block_d_pipeline.py).
    """
    calls: list[dict] = []
    bad_heading: dict[str, str] = {}

    def flaky_block_d_runner(
        page_slug: str, block_c: "C.BlockCArtifact", revision: int,
        *, previous_artifact: "D.BlockDArtifact | None" = None, retry_scope: list[str] | None = None,
    ) -> "D.BlockDArtifact":
        calls.append({"revision": revision, "previous_artifact": previous_artifact, "retry_scope": retry_scope})
        artifact = S.stub_agent_d(page_slug, block_c, revision)
        if revision == 1:
            bad_heading["value"] = artifact.triplets[0].heading_path
            broken = artifact.triplets[0].model_copy(update={"verified_source": D.VerifiedSource.UNVERIFIED})
            artifact = artifact.model_copy(update={"triplets": [broken] + artifact.triplets[1:]})
        return artifact

    sm = StateMachine(
        block_a_runner=S.stub_agent_a,
        block_b_runner=S.stub_agent_b,
        block_c_runner=S.stub_agent_c,
        block_d_runner=flaky_block_d_runner,
        block_e_runner=S.stub_agent_e,
    )
    result = sm.run("/bk/betboom/promokod/", make_niche_config())

    assert result.status == PipelineRunStatus.READY
    assert len(calls) == 2

    assert calls[0]["previous_artifact"] is None  # первый визит блока D — нечего переиспользовать
    assert calls[0]["retry_scope"] is None

    assert calls[1]["previous_artifact"] is not None  # ревизия 1 передана как previous_artifact
    assert calls[1]["previous_artifact"].meta.revision == 1
    assert calls[1]["retry_scope"] == [bad_heading["value"]]  # гейт назвал ровно виновный пассаж


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
