"""
Тесты Этапа 3 ТЗ: коллекторы + код-экстракторы + classifier_agent (stub) Блока A
на РЕАЛЬНЫХ файлах проекта (не синтетических фикстурах) — bbbold.xlsx (кастомный
SERP-парсер), legalbet GSC-выгрузка, реальная сохранённая страница конкурента.

Запуск: cd "AI agent content" && python3 -m pytest tests/ -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "agents" / "block_a") not in sys.path:
    sys.path.insert(0, str(_ROOT / "agents" / "block_a"))

GSC_EXPORT = _ROOT / "https___legalbet.ru_-Performance-on-Search-2026-07-27.xlsx"
SERP_EXPORT = _ROOT / "bbbold.xlsx"
COMPETITOR_PAGE = (
    _ROOT / "Промокод БетБум Июль 2026 — фрибет до 10000 ₽ при регистрации в БК BetBoom.mhtml"
)

pytestmark = pytest.mark.skipif(
    not (GSC_EXPORT.exists() and SERP_EXPORT.exists() and COMPETITOR_PAGE.exists()),
    reason="Реальные файлы проекта отсутствуют в этом окружении",
)

import collector_competitors as CC  # noqa: E402
import collector_gsc as CG  # noqa: E402
import collector_serp as CS  # noqa: E402
import predicate_extractor as PE  # noqa: E402
import vertex_extractor as VE  # noqa: E402
import bold_family_builder as BFB  # noqa: E402
import classifier_agent as CA  # noqa: E402
import attribute_map_agent as AMA  # noqa: E402
import pipeline as P  # noqa: E402
import question_map_builder as QMB  # noqa: E402

from schemas import block_a as A  # noqa: E402
from orchestrator.gates import GateStatus  # noqa: E402


# ---------------------------------------------------------------------------
# Коллекторы / чистый код по отдельности
# ---------------------------------------------------------------------------


def test_collector_gsc_parses_real_export():
    rows = CG.parse_gsc_export(GSC_EXPORT)
    assert len(rows) > 400  # реально 467 строк на момент теста
    assert CG.total_impressions(rows) > 0
    core = CG.find_core_vertex(rows)
    assert core is not None and "промокод" in core.query.lower()


def test_collector_serp_parses_real_bbbold_export():
    rows = CS.parse_serp_bold_export(SERP_EXPORT)
    assert len(rows) > 1000  # реально 4786 строк
    domains = CS.top_competitor_domains(rows)
    assert len(domains) >= 3
    assert all(count > 0 for _, count in domains)


def test_vertex_extractor_finds_entity_containing_vertices():
    gsc_rows = CG.parse_gsc_export(GSC_EXPORT)
    entity_words = {"промокод", "промокоды", "промо"}
    vertices = VE.extract_vertices(gsc_rows, entity_words)
    assert len(vertices) > 10
    # правило 1.4i: каждая вершина обязана содержать слово сущности
    for v in vertices:
        assert any(w in entity_words for w in v.vertex.split())
    coverage = VE.coverage_pct(vertices, CG.total_impressions(gsc_rows))
    assert coverage > 50.0  # реальная эмпирика — ~90% на дефолтных порогах


def test_predicate_extractor_finds_canonical_groups_on_real_bold_text():
    serp_rows = CS.parse_serp_bold_export(SERP_EXPORT)
    sentences_by_domain: dict[str, list[str]] = {}
    for r in serp_rows:
        if r.text_bold:
            sentences_by_domain.setdefault(r.domain, []).extend(PE.split_sentences(r.text_bold))

    stats = PE.build_vertex_predicate_stats("промокод бетбум", sentences_by_domain)
    assert stats.competitor_tf > 0
    # INPUT_PROCESS доминирует в эмпирике правила 9.9 (34% у конкурентов) — проверяем,
    # что реальные данные это подтверждают хотя бы направленно (входит в топ-3)
    top_group_names = [g for g, _ in stats.top_predicate_groups]
    assert "INPUT_PROCESS" in top_group_names


def test_bold_family_builder_produces_quality_filtered_families():
    gsc_rows = CG.parse_gsc_export(GSC_EXPORT)
    serp_rows = CS.parse_serp_bold_export(SERP_EXPORT)
    bold_pairs = [(r.domain, r.text_bold) for r in serp_rows[:1000] if r.text_bold]

    families = BFB.build_bold_families(bold_pairs, gsc_rows)
    assert len(families) > 0
    for f in families:
        # Правило 9.10, шаг 6: минимум 3 члена семьи, минимум 1 член с >=3 доменов
        assert f.family_size >= 3
        assert f.max_domains >= 3
        # FS_adjusted никогда не превышает FS (штраф только понижает)
        assert f.fs_adjusted <= f.fs + 1e-9


def test_collector_competitors_reads_real_mhtml_headings():
    page = CC.load_competitor_page(COMPETITOR_PAGE)
    assert page.url is not None and "tiu.ru" in page.url
    assert page.domain == "tiu.ru"
    assert len(page.headings) > 10
    assert any(h.level == 1 for h in page.headings)
    h1 = next(h for h in page.headings if h.level == 1)
    assert "промокод" in h1.text.lower()


def test_collector_competitors_body_text_excludes_nav_boilerplate():
    """
    2026-09-20: _extract_body_text раньше сохранял ВСЮ навигацию/футер как есть
    (голый regex-стрип тегов, agents/block_a/content_extractor.py не существовал) —
    на этой реальной странице (tiu.ru, листинг с гигантским мега-меню букмекеров)
    первые 3000 символов body_text, которые detect_gaps (agents/block_a/pipeline.py)
    получает как snippet, были ЦЕЛИКОМ меню — ни слова о промокоде BetBoom в
    бюджете, который реально уходит в LLM. content_extractor.smart_extract()
    (портировано из bigram_analysis/bigram_analysis.py) вырезает nav/header/footer
    и дедуплицирует шаблонные строки, так что текст начинается с реального
    контента страницы.
    """
    page = CC.load_competitor_page(COMPETITOR_PAGE)
    lead = page.body_text[:1000].lower()
    assert "промокод" in lead or "фрибет" in lead
    # старое мега-меню перечисляло букмекеров сплошным потоком через пробел —
    # быстрый маркер того, что мы всё ещё внутри nav, а не в контенте страницы
    assert "Пари БетБум Леон Винлайн Фонбет Марафон" not in page.body_text


# ---------------------------------------------------------------------------
# Полный пайплайн Блока A со stub-классификатором (без сети/ключа)
# ---------------------------------------------------------------------------


def make_niche_config() -> "A.NicheConfig":
    return A.NicheConfig(
        entity_frame=A.EntityFrameConfig(
            main_entity="промокод BetBoom", entity_type="продукт",
            trigger="поиск промокода перед регистрацией", context="YMYL-ниша беттинга",
        ),
        niche=A.NicheMeta(vertical="беттинг", is_ymyl=True),
        target=A.TargetConfig(target_query="промокод бетбум", url_slug="/bk/betboom/promokod/"),
        inputs_available=A.InputsAvailable(
            gsc_export=True, serp_highlights=True, competitors_list=True, wordstat_export=False
        ),
    )


def test_full_block_a_pipeline_on_real_files_passes_gate():
    stub = CA.StubClassifierClient(
        axes_result=CA.AxisGroupingBatch(
            axes=[
                CA.AxisGroupingResult(
                    axis_name="для старых игроков", axis_keywords=["старых", "игроков"], matched_queries=[]
                )
            ]
        ),
        gaps_result=CA.GapProposalBatch(
            h2_proposals=[
                CA.GapH2Proposal(
                    heading="Таблица сценариев выбора",
                    rationale="Нет Decision Support ни у одной страницы топа",
                    evidence="Проверено 10 сниппетов топа",
                ),
                CA.GapH2Proposal(
                    heading="Когда промокод не сработает",
                    rationale="Нет объяснения условий отказа ни у одного конкурента",
                    evidence="Проверено 10 сниппетов топа",
                ),
            ],
            fact_proposal=CA.GapFactProposal(
                fact="Максимальный фрибет по промокоду — 10 000 рублей",
                rationale="Конкретная цифра, которой нет ни у одного конкурента",
                evidence="Проверено 10 сниппетов топа",
            ),
        ),
    )

    artifact, gate_result = P.run_block_a(
        page_slug="/bk/betboom/promokod/",
        niche_config=make_niche_config(),
        gsc_export_path=GSC_EXPORT,
        serp_export_path=SERP_EXPORT,
        competitor_page_paths=[COMPETITOR_PAGE],
        classifier=stub,
    )

    # Секции, для которых реально есть данные и код в этом проходе
    assert artifact.a1_gsc_axes.available
    assert artifact.a7_vertices.available and len(artifact.a7_vertices.data["vertices"]) > 10
    assert artifact.a9_predicate_map.available
    assert artifact.a10_bold_families.available
    assert artifact.a11_gap_map.available and len(artifact.a11_gap_map.data["h2_proposals"]) == 2
    assert artifact.a11_gap_map.data["fact_proposal"] is not None
    assert artifact.a6_csm.available
    assert artifact.a13_question_map.available
    assert len(artifact.a13_question_map.data["questions"]) > 10  # реальные GSC-вопросы + заголовки конкурента
    # a2_catalog: без official_source_domain (не передан в этом тесте) SERP-consensus
    # fallback всё равно находит чужие промокоды конкурентов (>=3 независимых домена
    # ниши) — T20/DO_NOT_MENTION кластер для антипаттерна 2.6b (найдено реально на
    # проекте BetBoom: SPORTS/STAVKATV/VBRSPORT и т.п. — коды сторонних БК/агрегаторов).
    assert artifact.a2_catalog.available
    assert artifact.a2_catalog.data["clusters"][0]["frequency_tier"] == "НЕ упоминать"
    assert len(artifact.a2_catalog.data["clusters"][0]["main_words"]) > 0
    # a5_pfs: без official_source_domain OSL-слой (pfs_builder) пуст, а SERP-consensus
    # fallback тоже не набирает 3 независимых источника на один и тот же код (реальность
    # проекта: каждый агрегатор называет свой код) — НО с сессии 2026-09-14 Block A
    # автоматически домешивает сюда library/betting/ (fact_library авто-обогащение,
    # см. docstring build_block_a_artifact) — секция теперь available: реальные
    # library/betting/betboom/facts.jsonl (main_entity="промокод BetBoom" резолвится в
    # бренд "BetBoom" через _resolve_fact_library_entity) + library/betting/_generic/.
    assert artifact.a5_pfs.available
    assert artifact.a5_pfs.source == "fact_library/betting"
    assert len(artifact.a5_pfs.data["rows"]) > 0

    # a3_citation_groups: чистый код (citation_group_builder.py, 2.2c) — топ-15
    # биграмм/триграмм из GSC-хвостов по impr-весу, тот же источник, что a1/a7.
    assert artifact.a3_citation_groups.available
    assert len(artifact.a3_citation_groups.data["top_bigrams"]) > 0

    # Осознанно не реализованные в этом проходе секции — честно помечены, не имитированы.
    # a16_featured_snippets реализована кодом (collector_serp.featured_snippet_rows), но
    # реальный bbbold.xlsx этого проекта не содержит ни одной строки с is_featured=1
    # (проверено: все значения 0) — поэтому остаётся available=False на этих данных,
    # не потому что код не написан.
    assert set(artifact.unavailable_sections) == {
        "a4_paa_map", "a12_attribute_map", "a16_featured_snippets", "a17_intent_coverage",
    }

    # Гейт A->B (orchestrator/gates.py) реально проходит на этих данных
    assert gate_result.status == GateStatus.PASSED

    # Артефакт целиком проходит собственную Pydantic-валидацию (Этап 1) — уже
    # гарантировано конструктором, но explicit round-trip через JSON тоже должен пройти
    dumped = artifact.model_dump(mode="json")
    reloaded = A.BlockAArtifact.model_validate(dumped)
    assert reloaded.meta.page_slug == "/bk/betboom/promokod/"


def test_highlight_magnitudes_from_classify_axes_land_in_a10_bold_families():
    """2.1 (план внедрения legalbet-skill): classify_axes теперь получает
    bold_terms и возвращает highlight_magnitudes одним и тем же вызовом —
    они должны доехать до a10_bold_families.data, не потеряться по дороге."""
    stub = CA.StubClassifierClient(
        axes_result=CA.AxisGroupingBatch(
            axes=[CA.AxisGroupingResult(axis_name="промокод", axis_keywords=["промокод"], matched_queries=[])],
            highlight_magnitudes=[
                CA.HighlightMagnitude(term="10000 рублей", magnitude="fact", target_section_hint="условия бонуса"),
                CA.HighlightMagnitude(term="на сегодня", magnitude="freshness", target_section_hint="лид"),
            ],
        ),
    )

    artifact, _ = P.run_block_a(
        page_slug="/bk/betboom/promokod/",
        niche_config=make_niche_config(),
        gsc_export_path=GSC_EXPORT,
        serp_export_path=SERP_EXPORT,
        competitor_page_paths=[COMPETITOR_PAGE],
        classifier=stub,
    )

    assert artifact.a10_bold_families.available
    magnitudes = artifact.a10_bold_families.data["highlight_magnitudes"]
    assert magnitudes == [
        {"term": "10000 рублей", "magnitude": "fact", "target_section_hint": "условия бонуса"},
        {"term": "на сегодня", "magnitude": "freshness", "target_section_hint": "лид"},
    ]


def test_a11_gap_map_builds_from_competitor_pages_alone_without_serp():
    """Регрессия: раньше a11_gap_map строился ТОЛЬКО из SERP bold-фрагментов —
    проект без serp_export_path (напр. xmlriver недоступен) никогда не получал
    этот канал, хотя сохранённые HTML-страницы конкурентов часто есть и без
    SERP. Теперь detect_gaps получает срезы body_text уже загруженных страниц
    конкурентов, serp_export_path=None не мешает."""
    stub = CA.StubClassifierClient(
        axes_result=CA.AxisGroupingBatch(axes=[]),
        gaps_result=CA.GapProposalBatch(
            h2_proposals=[
                CA.GapH2Proposal(heading="H2 из body_text конкурента", rationale="r", evidence="e"),
                CA.GapH2Proposal(heading="Второй H2", rationale="r2", evidence="e2"),
            ],
            fact_proposal=CA.GapFactProposal(fact="факт", rationale="r", evidence="e"),
        ),
    )

    artifact, _gate_result = P.run_block_a(
        page_slug="/bk/betboom/promokod/",
        niche_config=make_niche_config(),
        gsc_export_path=GSC_EXPORT,
        serp_export_path=None,  # ключевое отличие от test_full_block_a_pipeline_on_real_files_passes_gate
        competitor_page_paths=[COMPETITOR_PAGE],
        classifier=stub,
    )

    assert artifact.a11_gap_map.available
    assert len(artifact.a11_gap_map.data["h2_proposals"]) == 2
    assert "detect_gaps" in stub.calls
    # source отражает реальную провенансу: без SERP — только local_saved_pages, без bbbold_serp_tool
    assert artifact.a11_gap_map.source == "local_saved_pages+classifier_agent"


def test_block_a_a12_stays_unavailable_without_attribute_map_client():
    """Опциональный клиент не передан -> a12 не выдумывается (паттерн 'нет источника')."""
    stub = CA.StubClassifierClient()
    artifact, _ = P.run_block_a(
        page_slug="/bk/betboom/promokod/",
        niche_config=make_niche_config(),
        gsc_export_path=GSC_EXPORT,
        serp_export_path=SERP_EXPORT,
        competitor_page_paths=[COMPETITOR_PAGE],
        classifier=stub,
    )
    assert artifact.a12_attribute_map.available is False


def test_block_a_a12_populated_from_attribute_map_client():
    """С клиентом A.12: строки агента доезжают до артефакта провалидированными по схеме."""
    stub_cls = CA.StubClassifierClient()
    attr_stub = AMA.StubAttributeMapClient(
        result=AMA.AttributeMapResult(
            rows=[
                AMA.AttributeMapRowOut(attribute_class=1, value="фрибет", source_kind="official_pfs", source="PFS: тип"),
                AMA.AttributeMapRowOut(attribute_class=4, value="15 000 ₽", source_kind="competitor_consensus", source="консенсус: a.ru, b.ru"),
                # дубль класса 4 — to_schema_rows обязан схлопнуть, оставив первый
                AMA.AttributeMapRowOut(attribute_class=4, value="20 000 ₽", source_kind="official_pfs", source="PFS: сумма"),
                # пустой value — обязан отброситься
                AMA.AttributeMapRowOut(attribute_class=5, value="   ", source_kind="official_pfs", source="PFS: срок"),
            ],
            unresolved_classes=[3, 9],
        )
    )
    artifact, _ = P.run_block_a(
        page_slug="/bk/betboom/promokod/",
        niche_config=make_niche_config(),
        gsc_export_path=GSC_EXPORT,
        serp_export_path=SERP_EXPORT,
        competitor_page_paths=[COMPETITOR_PAGE],
        classifier=stub_cls,
        attribute_map_client=attr_stub,
    )

    assert attr_stub.calls == ["build_attribute_map"]
    assert artifact.a12_attribute_map.available is True
    rows = artifact.a12_attribute_map.data["rows"]
    assert [r["attribute_class"] for r in rows] == [1, 4]  # дубль класса 4 схлопнут, пустой класс 5 отброшен
    assert rows[1]["value"] == "15 000 ₽"
    assert artifact.a12_attribute_map.data["unresolved_classes"] == [3, 9]
    assert "a12_attribute_map" not in set(artifact.unavailable_sections)

    # round-trip: BlockA12AttributeMap реально валидна
    reloaded = A.BlockAArtifact.model_validate(artifact.model_dump(mode="json"))
    assert reloaded.a12_attribute_map.available is True


# ---------------------------------------------------------------------------
# PAA / full-snippet / detect_consensus_topics — новые каналы (правки 2026-09-13)
# ---------------------------------------------------------------------------


def test_collector_serp_full_text_corpus_and_text_full_column(tmp_path):
    """text_full — новая опциональная колонка (живой xmlriver, не bbbold.xlsx
    офлайн); parse_serp_bold_export должен её прочитать, если она есть, и
    full_text_corpus должен вернуть только непустые значения."""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "results"
    ws.append(["query", "pos", "url", "domain", "base_domain", "title_bold", "text_bold", "is_featured", "text_full"])
    ws.append(["промокод бетбум", 1, "https://a.ru/x", "a.ru", "a.ru", "Бетбум", "Бетбум", 0, "Полный текст сниппета про Бетбум и промокод целиком."])
    ws.append(["промокод бетбум", 2, "https://b.ru/y", "b.ru", "b.ru", "", "", 0, ""])
    path = tmp_path / "serp_with_full_text.xlsx"
    wb.save(path)

    rows = CS.parse_serp_bold_export(path)
    assert len(rows) == 2
    assert rows[0].text_full == "Полный текст сниппета про Бетбум и промокод целиком."
    assert rows[1].text_full is None  # пустая ячейка -> None, не ""

    corpus = CS.full_text_corpus(rows)
    assert corpus == ["Полный текст сниппета про Бетбум и промокод целиком."]


def test_collector_serp_parse_paa_sheet_reads_optional_sheet(tmp_path):
    """parse_paa_sheet: честный пустой список без листа 'paa', реальные вопросы
    с дедупликацией, если лист есть — тот же паттерн 'нет источника', что у
    остальных секций Block A."""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "results"
    ws.append(["query", "url", "domain"])
    path_no_paa = tmp_path / "serp_no_paa.xlsx"
    wb.save(path_no_paa)
    assert CS.parse_paa_sheet(path_no_paa) == []

    wb2 = openpyxl.Workbook()
    ws2 = wb2.active
    ws2.title = "results"
    ws2.append(["query", "url", "domain"])
    paa_ws = wb2.create_sheet("paa")
    paa_ws.append(["query", "question"])
    paa_ws.append(["промокод бетбум", "Как получить промокод бетбум?"])
    paa_ws.append(["промокод бетбум", "как получить промокод бетбум?"])  # дубль по регистру
    paa_ws.append(["промокод бетбум", "Что даёт промокод при регистрации?"])
    path_with_paa = tmp_path / "serp_with_paa.xlsx"
    wb2.save(path_with_paa)

    questions = CS.parse_paa_sheet(path_with_paa)
    assert questions == ["Как получить промокод бетбум?", "Что даёт промокод при регистрации?"]


def test_question_map_builder_accepts_paa_questions():
    rows = QMB.build_question_map(
        gsc_rows=[],
        competitor_headings=[],
        paa_questions=["Как получить промокод бетбум?", "не вопрос без слова и знака"],
    )
    assert len(rows) == 1  # вторая строка не проходит _looks_like_question
    assert rows[0].source == A.QuestionSource.PAA
    assert rows[0].question_normalized == "Как получить промокод бетбум?"


def test_pipeline_wires_detect_consensus_topics_into_a11_gap_map():
    """Раньше detect_consensus_topics вызывался только вручную, разовым скриптом
    per-проект (см. legalbet_legalnye_bukmekery_hub/gap_approval_decisions.py).
    Теперь это штатная часть run_block_a: темы, которые покрывает большинство
    конкурентов, но нет среди наших GSC-осей, попадают в a11_gap_map тем же
    PENDING-путём, что и detect_gaps."""
    stub = CA.StubClassifierClient(
        axes_result=CA.AxisGroupingBatch(
            axes=[CA.AxisGroupingResult(axis_name="официальный сайт", axis_keywords=["сайт"], matched_queries=[])]
        ),
        gaps_result=CA.GapProposalBatch(
            h2_proposals=[
                CA.GapH2Proposal(heading="H2 из gap", rationale="r", evidence="e"),
                CA.GapH2Proposal(heading="Второй H2", rationale="r2", evidence="e2"),
            ],
            fact_proposal=CA.GapFactProposal(fact="факт", rationale="r", evidence="e"),
        ),
        consensus_topics_result=CA.ConsensusTopicBatch(
            proposals=[
                CA.ConsensusTopicProposal(
                    heading="Топ-10 лучших предложений", rationale="покрывают почти все конкуренты",
                    coverage_count=5, evidence="a.ru, b.ru, c.ru, d.ru, e.ru",
                ),
            ]
        ),
    )

    artifact, _gate_result = P.run_block_a(
        page_slug="/bk/betboom/promokod/",
        niche_config=make_niche_config(),
        gsc_export_path=GSC_EXPORT,
        serp_export_path=SERP_EXPORT,
        competitor_page_paths=[COMPETITOR_PAGE],
        classifier=stub,
    )

    assert "detect_consensus_topics" in stub.calls
    assert artifact.a11_gap_map.available
    headings = [p["heading"] for p in artifact.a11_gap_map.data["h2_proposals"]]
    assert "Топ-10 лучших предложений" in headings
    assert len(headings) == 3  # 2 из detect_gaps + 1 из detect_consensus_topics
    consensus_entry = next(p for p in artifact.a11_gap_map.data["h2_proposals"] if p["heading"] == "Топ-10 лучших предложений")
    assert "coverage=5" in consensus_entry["evidence"]
    assert "detect_consensus_topics" in artifact.a11_gap_map.source
    assert "detect_gaps" in artifact.a11_gap_map.source


def test_a17_intent_coverage_stays_unavailable_without_vertical():
    stub = CA.StubClassifierClient()
    artifact, _ = P.run_block_a(
        page_slug="/bk/betboom/promokod/",
        niche_config=make_niche_config(),
        gsc_export_path=GSC_EXPORT,
        serp_export_path=SERP_EXPORT,
        competitor_page_paths=[COMPETITOR_PAGE],
        classifier=stub,
    )
    assert artifact.a17_intent_coverage.available is False


def test_a17_intent_coverage_populated_from_real_betting_intents_library():
    """Реальный intents.json ('betting'), реальные GSC/CSR данные проекта — не
    синтетика. definitional должен реально сработать (та же лексика, что дала
    MANDATORY_H2 в scripts/run_intent_coverage_betboom_v5.py на этих же данных)."""
    stub = CA.StubClassifierClient()
    artifact, _ = P.run_block_a(
        page_slug="/bk/betboom/promokod/",
        niche_config=make_niche_config(),
        gsc_export_path=GSC_EXPORT,
        serp_export_path=SERP_EXPORT,
        competitor_page_paths=[COMPETITOR_PAGE],
        classifier=stub,
        intent_library_vertical="betting",
    )
    assert artifact.a17_intent_coverage.available is True
    assert "intent_library(betting)" in artifact.a17_intent_coverage.source
    matrix = artifact.a17_intent_coverage.data["matrix"]
    assert len(matrix) == len(ST_load_intents_count())
    pis = artifact.a17_intent_coverage.data["page_intent_set"]
    assert isinstance(pis, dict)
    assert "SKIP" not in pis.values()

    # round-trip
    reloaded = A.BlockAArtifact.model_validate(artifact.model_dump(mode="json"))
    assert reloaded.a17_intent_coverage.available is True


def ST_load_intents_count() -> list:
    import sys as _sys
    from pathlib import Path as _Path
    root = _Path(__file__).resolve().parent.parent
    if str(root) not in _sys.path:
        _sys.path.insert(0, str(root))
    from intent_library import store as _store
    return _store.load_intents("betting")


def test_classifier_agent_stub_records_calls_without_network():
    stub = CA.StubClassifierClient()
    rules = CA.load_rules_slice()
    assert len(rules) > 500  # срез правил реально не пустой

    stub.classify_axes(target_query="x", tail_queries=["x y"], rules=rules)
    stub.classify_headings(headings=["Что такое X"], axes=["core"], rules=rules)
    stub.detect_gaps(target_query="x", competitor_snippets=["..."], rules=rules)

    assert stub.calls == ["classify_axes", "classify_headings", "detect_gaps"]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
