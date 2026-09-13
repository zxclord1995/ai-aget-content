"""
Адаптерный слой: подключает РЕАЛЬНЫЕ agents/block_*/pipeline.py к Runner-протоколам
(BlockARunner..BlockERunner), которые ожидает orchestrator/state_machine.py.

До этого модуля StateMachine запускался в проде НИКОГДА — только в
tests/test_orchestrator.py против orchestrator/stub_agents.py. Реальные прогоны
(scripts/run_end_to_end_*.py, projects/*/run_block_*.py) вызывали
agents/block_*/pipeline.py напрямую и сами инлайново гоняли orchestrator/gates.py,
минуя state_machine.py, journal.py, artifact_store.py, human_review/queue.py
целиком. Этот модуль — единственное, чего не хватало, чтобы StateMachine стал
реальным способом прогона, а не мёртвым кодом: он не трогает ни один Protocol в
state_machine.py, а просто их реализует, замыкаясь на реальные клиенты/пути.

ВАЖНЫЙ АРХИТЕКТУРНЫЙ ЗАЗОР, который этот модуль обходит (не "чинит" — Protocol'ы
state_machine.py трогать нельзя по плану): сигнатуры раннеров передают агенту
СТРОГО артефакт непосредственного предшественника (ТЗ 2.3/2.4 — про то, что не
видит LLM-вызов внутри агента). Но реальные build_block_c/d/e_artifact() требуют
БОЛЬШЕ, чем только предыдущий блок:
  - build_block_c_artifact нужен block_a И block_b
  - build_block_d_artifact нужен block_a И block_c
  - build_block_e_artifact нужен block_a, block_b, block_c И block_d
Решение: пять раннеров, которые make_runners() возвращает, замкнуты на общий
process-local словарь _ancestor_cache — по мере прохождения блоков A->B->C->D->E
каждый раннер кладёт туда свой результат, и более поздние раннеры при необходимости
читают оттуда более старые артефакты. Это НЕ новый слой хранения — ArtifactStore
остаётся единственной персистентностью между процессами; кэш нужен только внутри
одного вызова StateMachine.run(), и корректно восстанавливается даже при resume
в новом процессе, поскольку run() всегда идёт с Блока A вперёд, и чекпойнт-шорткат
блока A (см. ниже) заполняет кэш прежде, чем до него доходят B/C/D/E.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from schemas import block_a as A
from schemas import block_b as B
from schemas import block_c as C
from schemas import block_d as D
from schemas import block_e as E
from schemas.common import PipelineBlock

from orchestrator.artifact_store import ArtifactStore
from orchestrator.state_machine import (
    BlockARunner, BlockBRunner, BlockCRunner, BlockDRunner, BlockERunner,
)

from agents.block_a import classifier_agent as CA
from agents.block_a import attribute_map_agent as AMA
from agents.block_a import pipeline as block_a_pipeline
from agents.block_b import skeleton_builder_agent as SBA
from agents.block_b import outline_builder_agent as OBA
from agents.block_b import pipeline as block_b_pipeline
from agents.block_c import lead_writer_agent as LWA
from agents.block_c import passage_writer_agent as PWA
from agents.block_c import passage_auditor_agent as PAA
from agents.block_c import editor_agent as EDA
from agents.block_c import competitor_coverage_agent as CCA
from agents.block_c import pipeline as block_c_pipeline
from agents.block_d import triplet_generator_agent as TGA
from agents.block_d import pipeline as block_d_pipeline
from agents.block_e import consensus_check_agent as CCH
from agents.block_e import pipeline as block_e_pipeline


# ---------------------------------------------------------------------------
# Конфигурация проекта и набор клиентов
# ---------------------------------------------------------------------------


@dataclass
class ProjectPaths:
    """Всё, что build_block_a_artifact() берёт с диска, плюс official_source_domain (a5_pfs)."""

    project_dir: Path
    gsc_export_path: Path | None = None
    serp_export_path: Path | None = None
    competitor_page_paths: list[Path] = field(default_factory=list)
    official_source_domain: str | None = None


@dataclass
class ClientSet:
    """Один LLM/HTTP-клиент на роль. real_client_set()/stub_client_set() ниже — две готовые сборки."""

    classifier: "CA.ClassifierClient"
    skeleton_builder: "SBA.SkeletonBuilderClient"
    outline_builder: "OBA.OutlineBuilderClient"
    lead_writer: "LWA.LeadWriterClient"
    passage_writer: "PWA.PassageWriterClient"
    passage_auditor: "PAA.PassageAuditorClient"
    triplet_generator: "TGA.TripletGeneratorClient"
    consensus_client: "CCH.ConsensusCheckClient"
    editor: "EDA.EditorClient | None" = None
    coverage_analyst: "CCA.CompetitorCoverageClient | None" = None
    attribute_map_client: "AMA.AttributeMapClient | None" = None


def real_client_set() -> ClientSet:
    """
    Реальные клиенты — тот же набор классов (Headless*Client через CLI `claude`,
    OpenRouterClassifierClient через OPENROUTER_API_KEY), что уже используется в
    scripts/run_end_to_end_legalbet_bookmakers_hub.py и *_betcity_app_v4.py для
    настоящей генерации. attribute_map_client оставлен None по умолчанию — ни один
    реальный прогон до этого момента его не подключал (a12_attribute_map остаётся
    available=False, это не регресс).
    """
    return ClientSet(
        classifier=CA.OpenRouterClassifierClient(),
        skeleton_builder=SBA.HeadlessSkeletonBuilderClient(),
        outline_builder=OBA.HeadlessOutlineBuilderClient(),
        lead_writer=LWA.HeadlessLeadWriterClient(),
        passage_writer=PWA.HeadlessPassageWriterClient(),
        passage_auditor=PAA.HeadlessPassageAuditorClient(),
        editor=EDA.HeadlessEditorClient(),
        coverage_analyst=CCA.HeadlessCompetitorCoverageClient(),
        triplet_generator=TGA.HeadlessTripletGeneratorClient(),
        consensus_client=CCH.HeadlessConsensusCheckClient(),
    )


def stub_client_set() -> ClientSet:
    """
    Без сети/ключей — для быстрого смоук-теста самой проводки (state_machine + эти
    адаптеры), не качества контента. Канны короткие, но ненулевые (пустой текст
    ломает часть code-based счётчиков в build_block_c_artifact, которые не рассчитаны
    на пустую строку) и содержат цифру — там, где гейты/счётчики её ищут.
    """
    stub_lead = LWA.LeadDraft(
        text="Тестовый лид-абзац: 3 факта для проверки проводки оркестратора.",
        numbers_count=1, brands_count=0,
        title_draft="Тестовый заголовок страницы для смоук-теста оркестратора",
        h1_draft="Тестовый H1 для смоук-теста",
        meta_description_draft="Тестовое мета-описание для смоук-теста проводки оркестратора, без реальных данных.",
    )
    stub_passage = PWA.PassageDraft(
        text="Атомарный ответ с фактом и числом 42 для проверки счётчиков блока C.",
        includes_hook=False,
    )
    return ClientSet(
        classifier=CA.StubClassifierClient(),
        skeleton_builder=SBA.StubSkeletonBuilderClient(),
        outline_builder=OBA.StubOutlineBuilderClient(),
        lead_writer=LWA.StubLeadWriterClient(draft=stub_lead),
        passage_writer=PWA.StubPassageWriterClient(default_draft=stub_passage),
        passage_auditor=PAA.StubPassageAuditorClient(),
        editor=EDA.StubEditorClient(),
        coverage_analyst=CCA.StubCompetitorCoverageClient(),
        triplet_generator=TGA.StubTripletGeneratorClient(),
        consensus_client=CCH.StubConsensusCheckClient(),
    )


@dataclass
class RunnerBundle:
    block_a_runner: BlockARunner
    block_b_runner: BlockBRunner
    block_c_runner: BlockCRunner
    block_d_runner: BlockDRunner
    block_e_runner: BlockERunner


# ---------------------------------------------------------------------------
# Сборка раннеров
# ---------------------------------------------------------------------------


def make_runners(
    paths: ProjectPaths,
    clients: ClientSet,
    *,
    artifact_store: ArtifactStore | None = None,
) -> RunnerBundle:
    ancestor_cache: dict[PipelineBlock, object] = {}

    def _load_checkpoint(block: PipelineBlock, page_slug: str, revision: int) -> dict | None:
        if artifact_store is None:
            return None
        return artifact_store.load(page_slug, block, revision)

    def _require_ancestor(block: PipelineBlock, caller: str) -> object:
        artifact = ancestor_cache.get(block)
        if artifact is None:
            raise RuntimeError(
                f"{caller}: в process-кэше нет артефакта {block.value} — раннер вызван вне "
                "нормального прохода StateMachine.run() (A всегда первым), либо кэш не был "
                "заполнен предыдущим шагом. Это баг проводки, не гейт-фейл."
            )
        return artifact

    def block_a_runner(page_slug: str, niche_config: "A.NicheConfig", revision: int) -> "A.BlockAArtifact":
        data = _load_checkpoint(PipelineBlock.A, page_slug, revision)
        if data is not None:
            artifact = A.BlockAArtifact.model_validate(data)
        else:
            artifact, pivot_warnings = block_a_pipeline.build_block_a_artifact(
                page_slug=page_slug,
                niche_config=niche_config,
                gsc_export_path=paths.gsc_export_path,
                serp_export_path=paths.serp_export_path,
                competitor_page_paths=paths.competitor_page_paths,
                classifier=clients.classifier,
                revision=revision,
                official_source_domain=paths.official_source_domain,
                attribute_map_client=clients.attribute_map_client,
            )
            for w in pivot_warnings:
                print(f"[Block A] pivot warning: {w}")
        ancestor_cache[PipelineBlock.A] = artifact
        return artifact

    def block_b_runner(page_slug: str, block_a: "A.BlockAArtifact", revision: int) -> "B.BlockBArtifact":
        data = _load_checkpoint(PipelineBlock.B, page_slug, revision)
        if data is not None:
            artifact = B.BlockBArtifact.model_validate(data)
        else:
            artifact = block_b_pipeline.build_block_b_artifact(
                page_slug=page_slug,
                block_a=block_a,
                skeleton_builder=clients.skeleton_builder,
                outline_builder=clients.outline_builder,
                revision=revision,
            )
        ancestor_cache[PipelineBlock.B] = artifact
        return artifact

    def block_c_runner(page_slug: str, block_b: "B.BlockBArtifact", revision: int) -> "C.BlockCArtifact":
        data = _load_checkpoint(PipelineBlock.C, page_slug, revision)
        if data is not None:
            artifact = C.BlockCArtifact.model_validate(data)
        else:
            block_a = _require_ancestor(PipelineBlock.A, "block_c_runner")
            artifact, semantic_warnings = block_c_pipeline.build_block_c_artifact(
                page_slug=page_slug,
                block_a=block_a,
                block_b=block_b,
                lead_writer=clients.lead_writer,
                passage_writer=clients.passage_writer,
                passage_auditor=clients.passage_auditor,
                revision=revision,
                editor=clients.editor,
                coverage_analyst=clients.coverage_analyst,
            )
            for w in semantic_warnings:
                print(f"[Block C] warning: {w}")
        ancestor_cache[PipelineBlock.C] = artifact
        return artifact

    def block_d_runner(page_slug: str, block_c: "C.BlockCArtifact", revision: int) -> "D.BlockDArtifact":
        data = _load_checkpoint(PipelineBlock.D, page_slug, revision)
        if data is not None:
            artifact = D.BlockDArtifact.model_validate(data)
        else:
            block_a = _require_ancestor(PipelineBlock.A, "block_d_runner")
            artifact, warnings = block_d_pipeline.build_block_d_artifact(
                page_slug=page_slug,
                block_a=block_a,
                block_c=block_c,
                triplet_generator=clients.triplet_generator,
                revision=revision,
            )
            for w in warnings:
                print(f"[Block D] warning: {w}")
        ancestor_cache[PipelineBlock.D] = artifact
        return artifact

    def block_e_runner(page_slug: str, block_d: "D.BlockDArtifact", revision: int) -> "E.BlockEArtifact":
        data = _load_checkpoint(PipelineBlock.E, page_slug, revision)
        if data is not None:
            artifact = E.BlockEArtifact.model_validate(data)
        else:
            block_a = _require_ancestor(PipelineBlock.A, "block_e_runner")
            block_b = _require_ancestor(PipelineBlock.B, "block_e_runner")
            block_c = _require_ancestor(PipelineBlock.C, "block_e_runner")
            # run_block_e (не build_block_e_artifact напрямую) — нужен побочный эффект
            # простановки publication_status=READY/READY_BLOCKED на артефакте; свой
            # gate_result отбрасываем, StateMachine всё равно пересчитает тот же
            # чистый gate_e_to_publish(artifact) сам.
            artifact, _gate_result = block_e_pipeline.run_block_e(
                page_slug=page_slug,
                block_a=block_a,
                block_b=block_b,
                block_c=block_c,
                block_d=block_d,
                consensus_client=clients.consensus_client,
                revision=revision,
            )
        ancestor_cache[PipelineBlock.E] = artifact
        return artifact

    return RunnerBundle(
        block_a_runner=block_a_runner,
        block_b_runner=block_b_runner,
        block_c_runner=block_c_runner,
        block_d_runner=block_d_runner,
        block_e_runner=block_e_runner,
    )
