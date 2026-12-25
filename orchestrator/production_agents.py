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
from agents.block_a import collector_competitors as collector_competitors_mod
from agents.block_a import collector_gsc as collector_gsc_mod
from agents.block_a import live_serp_collector as live_serp_collector_mod
from fact_library import generator_feed as fl_generator_feed_mod
from fact_library import store as fl_store_mod
from intent_library import coverage_matrix as intent_coverage_mod
from intent_library import store as intent_store_mod
from agents.block_a import pipeline as block_a_pipeline
from agents.block_a import semantic_gap_agent as SGA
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
    # У1/exclude_own_urls (SPEC-перестройка legalbet-text): домен сайта-публикатора
    # (напр. "legalbet.ru") — исключается из живого SERP-харвеста ДО построения
    # bold-семей/подсчёта конкурентов, иначе на повторных прогонах модель учится
    # на собственном ранее опубликованном выводе. Не путать с official_source_domain
    # выше (это домен ОПЕРАТОРА для PFS-доверия, напр. fonbet.ru) — разные роли.
    own_domain: str | None = None


@dataclass
class ClientSet:
    """Один LLM/HTTP-клиент на роль. real_client_set()/stub_client_set() ниже — две готовые сборки."""

    classifier: "CA.ClassifierClient"
    skeleton_builder: "SBA.SkeletonBuilderClient"
    outline_builder: "OBA.OutlineBuilderClient"
    semantic_gap_client: "SGA.SemanticGapClient | None"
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
    настоящей генерации.

    attribute_map_client (2026-09-29, по прямому запросу оператора — аудит на
    прогоне legalbet_promokod_baltbet показал, что таблицы Block C получаются
    абстрактными/без чисел ровно там, где писателю не дали конкретных
    per-entity фактов) — до этой правки оставался None: вся цепочка потребления
    (agents/block_c/pipeline.py::_attribute_lines_from_block_a ->
    passage_context -> "Проверенные атрибуты" в passage_writer_agent.py) была
    готова и ждала данных, но A.12 никогда не строился ни на одном реальном
    прогоне (a12_attribute_map оставался available=False — не регресс, просто
    неподключённый клиент). Источник тот же body_text, что уже собран для A.6
    CSM — включая нашу собственную self-страницу, если она передана как один
    из --competitor-page. Побочный эффект: Block E::AttributeCoverageCheck
    (правило E.8, YMYL, >=9/11 классов) теперь реально может блокировать
    публикацию, если по факту данных не хватает — это честный сигнал о нехватке
    источников, не баг.

    passage_writer — OpenRouterPassageWriterClient (Gemini 3.8 Flash), не Headless:
    решение оператора 2026-09-16 после сравнения вживую (см. докстринг
    DEFAULT_OPENROUTER_MODEL в agents/block_c/passage_writer_agent.py) — пассажи,
    самая дорогая по числу вызовов часть Блока C, переведены на отдельный usage-
    based биллинг OpenRouter, не съедающий лимит сессии Claude Code.
    """
    return ClientSet(
        classifier=CA.OpenRouterClassifierClient(),
        skeleton_builder=SBA.HeadlessSkeletonBuilderClient(),
        outline_builder=OBA.HeadlessOutlineBuilderClient(),
        semantic_gap_client=SGA.HeadlessSemanticGapClient(),
        lead_writer=LWA.HeadlessLeadWriterClient(),
        passage_writer=PWA.OpenRouterPassageWriterClient(),
        passage_auditor=PAA.HeadlessPassageAuditorClient(),
        editor=EDA.HeadlessEditorClient(),
        coverage_analyst=CCA.HeadlessCompetitorCoverageClient(),
        triplet_generator=TGA.HeadlessTripletGeneratorClient(),
        consensus_client=CCH.HeadlessConsensusCheckClient(),
        attribute_map_client=AMA.HeadlessAttributeMapClient(),
    )


def headless_client_set() -> ClientSet:
    """
    Вариант real_client_set() без OpenRouter: classifier и passage_writer тоже
    переведены на `claude -p` (Headless*Client), а не OpenRouter*Client — запасной
    путь на случай, если OPENROUTER_API_KEY не оплачен/недоступен (запрос
    оператора 2026-09-21). Всё остальное — то же самое, что уже было на Headless
    в real_client_set().

    Явный компромисс, не бесплатный: passage_writer — самая частая LLM-роль в
    Block C (~14-20 вызовов на страницу, см. докстринг DEFAULT_OPENROUTER_MODEL
    в agents/block_c/passage_writer_agent.py) и здесь она идёт через headless
    `claude -p`, то есть расходует лимит сессии Claude Code/подписки, а не
    отдельный usage-based биллинг OpenRouter — тот самый компромисс, ради
    которого operator 2026-09-16 изначально перевёл passage_writer на
    OpenRouter. Использовать, когда это приемлемо (или единственный доступный
    вариант), не как замену real_client_set() по умолчанию.
    """
    return ClientSet(
        classifier=CA.HeadlessClassifierClient(),
        skeleton_builder=SBA.HeadlessSkeletonBuilderClient(),
        outline_builder=OBA.HeadlessOutlineBuilderClient(),
        semantic_gap_client=SGA.HeadlessSemanticGapClient(),
        lead_writer=LWA.HeadlessLeadWriterClient(),
        passage_writer=PWA.HeadlessPassageWriterClient(),
        passage_auditor=PAA.HeadlessPassageAuditorClient(),
        editor=EDA.HeadlessEditorClient(),
        coverage_analyst=CCA.HeadlessCompetitorCoverageClient(),
        triplet_generator=TGA.HeadlessTripletGeneratorClient(),
        consensus_client=CCH.HeadlessConsensusCheckClient(),
        attribute_map_client=AMA.HeadlessAttributeMapClient(),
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
        semantic_gap_client=SGA.StubSemanticGapClient(),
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
            extra_serp_rows: list = []
            extra_competitor_pages: list = []
            # Живой сбор XMLRIVER по топ-20 запросам + 1-2 живых конкурента
            # (запрос оператора 2026-09-16) — работает всегда, когда есть GSC/
            # Wordstat/Ahrefs-источник частот; недоступность XMLRIVER ловит
            # preflight.check_xmlriver() ДО старта прогона (scripts/run_pipeline.py),
            # здесь — best-effort с понятным warning, не падение середины Block A
            # (тот же принцип, что и у остальных code-коллекторов этого блока).
            # is_stub-проверка: stub_client_set() не должен тайно бить в реальную
            # сеть только потому, что тесту подсунули настоящий gsc_export_path
            # (см. tests/test_production_agents.py) — тот же контракт, что и у
            # classifier/skeleton_builder/etc., которые в стабе не ходят в сеть.
            is_stub = type(clients.classifier).__name__.startswith("Stub")
            if paths.gsc_export_path is not None and not is_stub:
                try:
                    gsc_rows = collector_gsc_mod.parse_gsc_export(paths.gsc_export_path)
                    existing_domains = {
                        p.domain for p in collector_competitors_mod.load_competitor_pages(
                            paths.competitor_page_paths
                        ) if p.domain
                    }
                    live_outcome = live_serp_collector_mod.collect_live_serp_and_competitors(
                        gsc_rows, existing_competitor_domains=existing_domains,
                        own_domain=paths.own_domain,
                    )
                    extra_serp_rows = live_outcome.serp_rows
                    extra_competitor_pages = live_outcome.competitor_pages
                    for w in live_outcome.warnings:
                        print(f"[Block A] live SERP warning: {w}")
                except Exception as exc:
                    print(f"[Block A] живой сбор XMLRIVER пропущен (best-effort): {exc}")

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
                extra_serp_rows=extra_serp_rows,
                extra_competitor_pages=extra_competitor_pages,
            )
            for w in pivot_warnings:
                print(f"[Block A] pivot warning: {w}")

            # A.17 Page Intent Set (2026-09-17, по прямому запросу оператора —
            # "модели придумывают странные аишные заголовки"): intent_library/
            # существовал и был протестирован (tests/test_intent_library.py), но
            # ни разу не вызывался из реального прогона — a17_intent_coverage
            # оставалась available=False на каждой живой странице, включая эту.
            # Без неё skeleton_builder обосновывает доп. H2 (сверх узкого набора
            # GSC-осей) только общими знаниями о нише ("Отзывы игроков",
            # "Методология рейтинга" — темы, звучащие уместно для рейтинговой
            # страницы БК, но не подтверждённые реальным спросом/конкурентами
            # ЭТОЙ страницы) — то и есть источник "аишных" заголовков. Здесь —
            # тот же расчёт, что уже проверен вживую в
            # scripts/demo_intent_library_into_block_b.py, теперь на постоянной
            # основе для любой страницы с library/<vertical>/intents.json.
            # gsc_rows парсится заново (не из a1_gsc_axes) — coverage_matrix
            # считает сигналы по ОТДЕЛЬНЫМ запросам с их impr, а не по уже
            # агрегированным в оси суммам (тот же принцип, что и в демо-скрипте).
            try:
                vertical_slug = {"беттинг": "betting"}.get(
                    niche_config.niche.vertical.strip().lower(), niche_config.niche.vertical,
                )
                intents = intent_store_mod.load_intents(vertical_slug) if not is_stub else []
                if intents and paths.gsc_export_path is not None:
                    gsc_rows = collector_gsc_mod.parse_gsc_export(paths.gsc_export_path)
                    total_impr = collector_gsc_mod.total_impressions(gsc_rows)
                    csr_headings_by_competitor = {
                        c["competitor_name"]: [h.get("heading_text", "") for h in c.get("headings", [])]
                        for c in (artifact.a6_csm.data.get("competitors", []) if artifact.a6_csm.available else [])
                        if isinstance(c, dict) and c.get("competitor_name")
                    }
                    paa_questions = [
                        q["question_normalized"]
                        for q in (artifact.a13_question_map.data.get("questions", []) if artifact.a13_question_map.available else [])
                        if isinstance(q, dict) and q.get("source") == "PAA" and q.get("question_normalized")
                    ]
                    bold_phrases = [
                        f["parent_phrase"]
                        for f in (artifact.a10_bold_families.data.get("families", []) if artifact.a10_bold_families.available else [])
                        if isinstance(f, dict) and f.get("parent_phrase")
                    ]
                    matrix = intent_coverage_mod.build_coverage_matrix(
                        intents, gsc_rows=gsc_rows, total_impr=total_impr,
                        csr_headings_by_competitor=csr_headings_by_competitor,
                        paa_questions=paa_questions, bold_phrases=bold_phrases,
                    )
                    page_intent_set = intent_coverage_mod.page_intent_set(matrix)
                    artifact = artifact.model_copy(update={
                        "a17_intent_coverage": A.FlexibleSection(
                            available=True,
                            source=f"gsc_ui_export+csm+intent_library({vertical_slug})",
                            schema_hint="BlockA17IntentCoverage",
                            data={
                                "matrix": [e.model_dump(mode="json") for e in matrix],
                                "page_intent_set": page_intent_set,
                            },
                        )
                    })
                    accepted = [k for k, v in page_intent_set.items() if v != "SKIP"]
                    print(f"[Block A] A.17 intent coverage: {len(accepted)}/{len(intents)} intent(s) triggered: {accepted}")
            except Exception as exc:
                print(f"[Block A] A.17 intent coverage пропущена (best-effort): {exc}")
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
                semantic_gap_client=clients.semantic_gap_client,
                revision=revision,
            )
        ancestor_cache[PipelineBlock.B] = artifact
        return artifact

    def block_c_runner(
        page_slug: str,
        block_b: "B.BlockBArtifact",
        revision: int,
        *,
        previous_artifact: "C.BlockCArtifact | None" = None,
        retry_scope: list[str] | None = None,
    ) -> "C.BlockCArtifact":
        # previous_artifact/retry_scope — declared здесь специально (см.
        # orchestrator/state_machine.py._run_block — раннер получает их только если
        # сам их объявляет): позволяет build_block_c_artifact точечно перегенерировать
        # (точнее, ПРАВИТЬ) только пассажи, названные гейтом E->publish (4.1f,
        # цитатные группы) — см. её докстринг про формат "heading :: phrase".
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
                triplet_generator=clients.triplet_generator,
                official_source_domain=paths.official_source_domain,
                previous_artifact=previous_artifact,
                retry_scope=retry_scope,
            )
            for w in semantic_warnings:
                print(f"[Block C] warning: {w}")
        ancestor_cache[PipelineBlock.C] = artifact
        return artifact

    def block_d_runner(
        page_slug: str,
        block_c: "C.BlockCArtifact",
        revision: int,
        *,
        previous_artifact: "D.BlockDArtifact | None" = None,
        retry_scope: list[str] | None = None,
    ) -> "D.BlockDArtifact":
        # previous_artifact/retry_scope — declared здесь специально (см.
        # orchestrator/state_machine.py._run_block — раннер получает их только если
        # сам их объявляет): позволяет build_block_d_artifact перегенерировать
        # триплеты ТОЛЬКО для пассажей, названных гейтом D->E виновными (Hallucination
        # Audit, код, не LLM), а не для всех 13+ пассажей страницы на каждый ретрай.
        data = _load_checkpoint(PipelineBlock.D, page_slug, revision)
        if data is not None:
            artifact = D.BlockDArtifact.model_validate(data)
        else:
            block_a = _require_ancestor(PipelineBlock.A, "block_d_runner")
            # fact_library — те же 78 _generic-фактов ниши (лицензирование/налоги/
            # регулирование), что и merge в Block A (agents/block_a/pipeline.py:
            # _fact_library_vertical_slug), но Block D их не видел вообще до этой
            # правки: hallucination_audit сверяет триплеты ТОЛЬКО с block_a.a5_pfs,
            # а limit_generic=10 в самом merge (fact_library/generator_feed.py)
            # отсекает большую часть библиотеки от a5_pfs — реальные, уже
            # верифицированные факты (напр. "легальный оператор = юрлицо РФ")
            # оставались недоступны Block D и уходили в UNVERIFIED (реальный
            # прогон 2026-09-16 нашёл этот пробел — раньше чинилось вручную в
            # разовом resume-скрипте одного проекта, здесь — на постоянной основе).
            extra_pfs_rows: list = []
            try:
                vertical_slug = {"беттинг": "betting"}.get(
                    block_a.niche_config.niche.vertical.strip().lower(),
                    block_a.niche_config.niche.vertical,
                )
                if fl_store_mod.vertical_dir(vertical_slug).exists():
                    extra_pfs_rows = fl_generator_feed_mod.pfs_rows(vertical_slug, None, limit=100)
            except Exception as exc:
                print(f"[Block D] fact_library extra_pfs_rows пропущены (best-effort): {exc}")

            artifact, warnings = block_d_pipeline.build_block_d_artifact(
                page_slug=page_slug,
                block_a=block_a,
                block_c=block_c,
                triplet_generator=clients.triplet_generator,
                revision=revision,
                extra_pfs_rows=extra_pfs_rows,
                previous_artifact=previous_artifact,
                retry_scope=retry_scope,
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
