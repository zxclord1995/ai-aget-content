"""
Unit-тесты Pydantic-схем block_a..block_e против реальных примеров из
Master Prompt v6.6 (кейс /bk/fonbet/promokod/ и /freebet/15000/).

Цель — не проверить бизнес-гейты (это Этап 2, orchestrator/gates.py), а убедиться,
что схемы:
  1. Конструируются на реальной форме данных из документа без потери полей.
  2. Их non-raising computed-свойства (используемые будущими гейтами/чек-листами)
     дают правильный результат на конкретных числах из документа.

Запуск: cd "AI agent content" && python3 -m pytest tests/ -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _load import block_a, block_b, block_c, block_d, block_e  # noqa: E402

A = block_a
B = block_b
C = block_c
D = block_d
E = block_e


# ---------------------------------------------------------------------------
# Общие фикстуры
# ---------------------------------------------------------------------------


def make_niche_config() -> A.NicheConfig:
    return A.NicheConfig(
        entity_frame=A.EntityFrameConfig(
            main_entity="промокод Fonbet",
            entity_type="продукт",
            trigger="пользователь ищет промокод для регистрации в БК Фонбет",
            context="YMYL-ниша беттинга, конкурентная выдача, продукт с pivot=промокод",
        ),
        niche=A.NicheMeta(
            vertical="беттинг",
            is_ymyl=True,
            is_geo_page=False,
            optimize_for_aio=True,
            use_bold_anchor_overlay=True,
            page_type=A.PageType.NICHE,
            product_pivot=A.ProductPivot.PROMOKOD,
        ),
        target=A.TargetConfig(
            target_query="промокод фонбет",
            url_slug="/bk/fonbet/promokod/",
        ),
        inputs_available=A.InputsAvailable(
            gsc_export=True, serp_highlights=True, competitors_list=True, wordstat_export=False
        ),
    )


# ---------------------------------------------------------------------------
# Block A — реальные данные из раздела 1.4c / 1.4b / 1.4i / 9.9 / 9.10 / 1.5
# ---------------------------------------------------------------------------


def test_block_a_full_artifact_from_document_examples():
    niche_config = make_niche_config()

    # 1.4c: реальная таблица осей для вершины "фонбет за регистрацию"
    gsc_rows = [
        ("Фрибет", ["фрибет", "фрибеты"], 3950, 15.0),
        ("Без депозита", ["без депозита", "бездепозитный"], 2832, 11.0),
        ("Бонус", ["бонус", "бонусы", "приветственный"], 2718, 10.0),
        ("Новым игрокам", ["новым", "игрокам", "клиентам"], 2700, 10.0),
        ("Сумма 15000", ["15000", "15", "тысяч", "рублей"], 2664, 10.0),
        ("Как получить", ["как", "получить", "дает", "дают"], 2643, 10.0),
        ("Промокод", ["промокод"], 666, 2.5),
        ("Условия", ["условия", "правда", "что"], 662, 2.5),
        ("Год", ["2026", "2025"], 161, 0.6),
    ]
    total_impr = sum(r[2] for r in gsc_rows)
    axes = [
        A.GscAxisRow(
            axis_name=name,
            axis_keywords=kws,
            impr_sum=impr,
            impr_pct=pct,
            class_1_4h=A.AxisClass1_4h.MANDATORY_H2 if pct >= 10 else A.AxisClass1_4h.FAQ_ONLY,
            morph_groups=[name.lower()] if pct >= 3 else [],
        )
        for name, kws, impr, pct in gsc_rows
    ]
    a1 = A.BlockA1GscAxes(
        core_vertex_query="фонбет за регистрацию", total_impr=total_impr, axes=axes
    )

    # 1.4b: реальные кластеры T1-Tn (в т.ч. T2b — проверка regex cluster_id)
    a2 = A.BlockA2Catalog(
        source_query="фрибет фонбет 15000 новым",
        clusters=[
            A.TnClusterRow(
                cluster_id="T1", cluster_name="Бонус-тип",
                frequency_tier=A.FrequencyTier.HUNDREDS, main_words=["фрибет", "бонус", "акция"],
            ),
            A.TnClusterRow(
                cluster_id="T2b", cluster_name="Диапазон сумм",
                frequency_tier=A.FrequencyTier.MEDIUM, main_words=["от 100 до 15 000"],
            ),
            A.TnClusterRow(
                cluster_id="T9", cluster_name="Бренд",
                frequency_tier=A.FrequencyTier.HUNDREDS, main_words=["фонбет", "fonbet"],
            ),
            A.TnClusterRow(
                cluster_id="T20", cluster_name="Конкурентные коды",
                frequency_tier=A.FrequencyTier.DO_NOT_MENTION, main_words=["rbmax", "gift200"],
            ),
        ],
        official_source_domain="fon.bet",
    )

    # 2.2c: реальные топ-биграммы/триграммы по impr
    a3 = A.BlockA3CitationGroups(
        top_bigrams=[
            A.CitationGroupRow(phrase="при регистрации", n_words=2, impr_sum=6936),
            A.CitationGroupRow(phrase="старых пользователей", n_words=2, impr_sum=2113),
            A.CitationGroupRow(phrase="без депозита", n_words=2, impr_sum=1709),
        ],
        top_trigrams=[
            A.CitationGroupRow(phrase="фонбет при регистрации", n_words=3, impr_sum=2861),
            A.CitationGroupRow(phrase="для старых пользователей", n_words=3, impr_sum=2113),
        ],
    )
    assert a3.top_bigrams[0].is_mandatory is True  # impr 6936 > 400

    a4 = A.BlockA4PaaMap(
        questions=[
            A.PaaQuestionRow(
                question="Что такое промокод на Фонбет", trigger_count=196,
                fanout_axis=A.FanOutAxisType.DEFINITIONAL, is_gap=True,
            )
        ]
    )

    # 1.4b-EXT: реальная строка PFS
    a5 = A.BlockA5Pfs(
        rows=[
            A.PfsRow(
                parameter="Срок жизни купона", value="7 дней",
                source_url="https://fon.bet/help-center/welcome-15k-id2036",
                confidence=1.0, duplicates_in_serp=47,
                source_consensus_count=3, usage_locations=["LEAD", "H2 Как отыграть"],
            )
        ]
    )

    # 1.4f: реальные конкуренты CSR
    a6 = A.BlockA6Csm(
        competitors=[
            A.CsmCompetitorRow(
                competitor_name="legalbet.ru", main_url="https://legalbet.ru/...",
                semantic_count=14, structural_count=3,
                structural_completeness=A.StructuralCompleteness.FULL,
            ),
            A.CsmCompetitorRow(
                competitor_name="metaratings.ru", main_url="https://metaratings.ru/...",
                semantic_count=12, structural_count=2,
                structural_completeness=A.StructuralCompleteness.FULL,
            ),
        ]
    )
    assert a6.competitor_count == 2

    # 1.4i: реальная вершина "промокод фонбет" (22 677 impr, 194 запроса)
    a7 = A.BlockA7Vertices(
        vertices=[
            A.VertexRow(
                vertex="промокод фонбет", impr_sum=22677, n_queries=194,
                primary_h2="H2-1 Что такое",
                top_qualifiers=["на сегодня", "для старых", "при регистрации", "секретный", "2026"],
            ),
            A.VertexRow(
                vertex="фонбет промокод", impr_sum=9263, n_queries=109,
                primary_h2="H2-1 Что такое",
                top_qualifiers=["при регистрации", "на сегодня", "фрибет", "сейчас"],
            ),
        ]
    )

    # 9.9: реальные predicate-группы для "промокод фонбет"
    a9 = A.BlockA9PredicateMap(
        entries=[
            A.VertexPredicateData(
                vertex="промокод фонбет", competitor_tf=11,
                top_predicate_groups=[
                    A.PredicateGroupWeight(group=A.PredicateGroup.WORK_FUNCTION, weight=213),
                    A.PredicateGroupWeight(group=A.PredicateGroup.INPUT_PROCESS, weight=158),
                    A.PredicateGroupWeight(group=A.PredicateGroup.IS_DEFINITION, weight=89),
                ],
                gap_predicate_groups=[A.PredicateGroup.PUBLISH_SOURCE],
                overlap_penalty_predicates=["действует", "активируется"],
            )
        ]
    )

    # 9.10: реальная bold-семья "фрибет до 15 000 рублей за регистрацию" (FS=1786)
    a10 = A.BlockA10BoldFamilies(
        families=[
            A.BoldFamilyRow(
                parent_phrase="фрибет до 15 000 рублей за регистрацию",
                family_size=10, max_domains=5, total_uses_g=1200, total_uses_y=586,
                fs=1786.0, fs_adjusted=1786.0, overlap_rank=0,
                primary_h2="H2-1 Что такое", contains_vertices=["фрибет фонбет 15000"],
                forecast_keys=1786, source_of_idea=A.BoldAnchorSource.NEW_FORMULA,
                status=A.BoldAnchorStatus.IN_TEXT, uniqueness_pct=44.0,
            )
        ]
    )

    # 1.5: открытый GAP-анализ — 2 H2-предложения + 1 факт, не раскрытые топом
    # /bk/fonbet/promokod/, оба ожидают ручной валидации (status=PENDING по умолчанию)
    a11 = A.BlockA11GapMap(
        h2_proposals=[
            A.GapH2Proposal(
                heading="Таблица сценариев выбора",
                rationale="В топе нет таблицы 'ситуация -> рекомендация -> причина'",
                evidence="Проверено 10 страниц топа, ни у одной нет Decision Support таблицы",
            ),
            A.GapH2Proposal(
                heading="Когда промокод не сработает",
                rationale="Нет объяснения условий отказа ни у одного конкурента",
                evidence="Проверено 10 страниц топа",
            ),
        ],
        fact_proposal=A.GapFactProposal(
            fact="Максимальный фрибет по промокоду Fonbet — 15 000 рублей",
            rationale="Конкретная цифра, которой нет ни у одного конкурента",
            evidence="Проверено 10 страниц топа",
        ),
    )

    # Секции A.1-A.11 хранятся как FlexibleSection: этот проект имеет чистые данные,
    # поэтому каждая строгая reference-модель (a1..a11, уже сконструированные выше и
    # провалидированные) заворачивается в FlexibleSection(data=...model_dump()).
    # Компонент с отсутствующим источником (напр. нет GSC) остался бы FlexibleSection()
    # по умолчанию — available=False, data=None (см. test_block_a_missing_gsc_source_project).
    artifact = A.BlockAArtifact(
        meta=A.ArtifactMeta(page_slug="/bk/fonbet/promokod/", block=A.PipelineBlock.A),
        niche_config=niche_config,
        pivot_decision=A.PivotDecision(
            needs_own_page=True,
            fanout_axes=[
                A.FanOutAxisEntry(axis_type=A.FanOutAxisType.DEFINITIONAL, reformulation="что такое промокод фонбет"),
                A.FanOutAxisEntry(axis_type=A.FanOutAxisType.PROCEDURAL, reformulation="как активировать промокод фонбет"),
            ],
            unique_entities_pct_vs_cluster=40.0,
        ),
        a1_gsc_axes=A.FlexibleSection(
            available=True, source="gsc_ui_export", schema_hint="BlockA1GscAxes",
            data=a1.model_dump(mode="json"),
        ),
        a2_catalog=A.FlexibleSection(
            available=True, source="bbbold_serp_tool", schema_hint="BlockA2Catalog",
            data=a2.model_dump(mode="json"),
        ),
        a3_citation_groups=A.FlexibleSection(
            available=True, source="gsc_ui_export", schema_hint="BlockA3CitationGroups",
            data=a3.model_dump(mode="json"),
        ),
        a4_paa_map=A.FlexibleSection(
            available=True, source="bbbold_serp_tool", schema_hint="BlockA4PaaMap",
            data=a4.model_dump(mode="json"),
        ),
        a5_pfs=A.FlexibleSection(
            available=True, source="manual", schema_hint="BlockA5Pfs", data=a5.model_dump(mode="json"),
        ),
        a6_csm=A.FlexibleSection(
            available=True, source="bbbold_serp_tool", schema_hint="BlockA6Csm",
            data=a6.model_dump(mode="json"),
        ),
        a7_vertices=A.FlexibleSection(
            available=True, source="gsc_ui_export", schema_hint="BlockA7Vertices",
            data=a7.model_dump(mode="json"),
        ),
        a9_predicate_map=A.FlexibleSection(
            available=True, source="bbbold_serp_tool", schema_hint="BlockA9PredicateMap",
            data=a9.model_dump(mode="json"),
        ),
        a10_bold_families=A.FlexibleSection(
            available=True, source="bbbold_serp_tool", schema_hint="BlockA10BoldFamilies",
            data=a10.model_dump(mode="json"),
        ),
        a11_gap_map=A.FlexibleSection(
            available=True, source="manual", schema_hint="BlockA11GapMap", data=a11.model_dump(mode="json"),
        ),
        a12_attribute_map=A.FlexibleSection(
            available=True, source="manual", schema_hint="BlockA12AttributeMap",
            data=A.BlockA12AttributeMap(
                rows=[
                    A.AttributeMapRow(attribute_class=A.AttributeClass.COVERAGE, value="активирует фрибет, применяется при регистрации"),
                    A.AttributeMapRow(attribute_class=A.AttributeClass.TRIGGER_CASE, value="зачисляется после идентификации"),
                    A.AttributeMapRow(attribute_class=A.AttributeClass.PRICE, value="бесплатно, никаких комиссий"),
                    A.AttributeMapRow(attribute_class=A.AttributeClass.SIZE, value="от 100 до 15 000 ₽"),
                    A.AttributeMapRow(attribute_class=A.AttributeClass.PERIOD, value="применяется при регистрации; фрибет действует 7 дней"),
                    A.AttributeMapRow(attribute_class=A.AttributeClass.TERRITORY, value="доступно гражданам РФ, страны действия — РФ"),
                    A.AttributeMapRow(attribute_class=A.AttributeClass.CHANNELS, value="доступен у партнёров VBR + офсайт fon.bet + приложение Fonbet"),
                    A.AttributeMapRow(attribute_class=A.AttributeClass.EXCLUSIONS, value="не применяется к старым клиентам, не суммируется с другими бонусами"),
                    A.AttributeMapRow(attribute_class=A.AttributeClass.ACTIVATION, value="4 шага: регистрация -> промокод -> депозит -> ставка с коэф >= 1.4"),
                    A.AttributeMapRow(attribute_class=A.AttributeClass.ALGORITHM, value="1. Перейти на fon.bet 2. Указать VBRSPORT 3. Пройти идентификацию 4. Сделать ставку"),
                    A.AttributeMapRow(attribute_class=A.AttributeClass.DIFFERENCES, value="партнёрский даёт 15 000 ₽ vs офсайт 1 500 ₽"),
                ]
            ).model_dump(mode="json"),
        ),
        a13_question_map=A.FlexibleSection(
            available=True, source="gsc_ui_export+local_saved_pages", schema_hint="BlockA13QuestionMap",
            data=A.BlockA13QuestionMap(
                questions=[
                    A.QuestionRow(
                        question_id="Q1", question_normalized="Как получить промокод фонбет?",
                        source=A.QuestionSource.GSC, impr_gsc=120, answer_intent="process_step_modal",
                    ),
                ]
            ).model_dump(mode="json"),
        ),
        a16_featured_snippets=A.FlexibleSection(
            available=True, source="bbbold_serp_tool", schema_hint="BlockA16FeaturedSnippets",
            data=A.BlockA16FeaturedSnippets(
                rows=[
                    A.FeaturedSnippetRow(
                        query="промокод фонбет 2026", domain="otolar-centre.ru",
                        snippet_text="Промокод Фонбет 2026 — это код VBRSPORT для фрибета 15000 рублей.",
                        impr=500, fs_format=A.FeaturedSnippetFormat.DEFINITION,
                    ),
                ]
            ).model_dump(mode="json"),
        ),
        a17_intent_coverage=A.FlexibleSection(
            available=True, source="gsc_ui_export+intent_library(betting)", schema_hint="BlockA17IntentCoverage",
            data={
                "matrix": [
                    {
                        "intent_id": "diagnostic", "description": "почему не работает",
                        "default_formula": "F5", "signals": {"gsc_impr_pct": 0.0, "csr_coverage_count": 2.0},
                        "decision": "MANDATORY_MID", "matched_gsc_queries": [], "matched_csr_headings": [],
                        "matched_paa_questions": [], "matched_bold_phrases": [],
                    },
                ],
                "page_intent_set": {"diagnostic": "MANDATORY_MID"},
            },
        ),
    )

    assert artifact.meta.block == A.PipelineBlock.A
    assert artifact.a1_gsc_axes.data["total_impr"] == 18996
    assert artifact.unavailable_sections == []
    assert len(artifact.a12_attribute_map.data["rows"]) == 11  # 3.12: все 11 классов атрибутов
    # Гейт A->B (буквально): каждая ось impr>=3% имеет >=1 морфо-группу.
    # Секция гибкая, поэтому гейт-код обязан доставать поля защитно (dict.get), а не
    # полагаться на строгий тип — здесь это делает сам тест, чтобы зафиксировать паттерн.
    axes = artifact.a1_gsc_axes.data.get("axes", [])
    missing = [ax for ax in axes if ax.get("impr_pct", 0) >= 3 and not ax.get("morph_groups")]
    assert missing == []


def test_block_a_project_without_gsc_access():
    """
    Реальный сценарий: проект без доступа к GSC (только SERP-парсер вроде bbbold.xlsx).
    a1/a3/a7 (GSC-зависимые секции) остаются available=False по умолчанию — конструктор
    не требует их и не падает; a2/a6 (SERP-зависимые) заполнены.
    """

    niche_config = make_niche_config()
    niche_config = niche_config.model_copy(
        update={
            "inputs_available": A.InputsAvailable(
                gsc_export=False, serp_highlights=True, competitors_list=True, wordstat_export=False
            )
        }
    )

    artifact = A.BlockAArtifact(
        meta=A.ArtifactMeta(page_slug="/bk/betboom/promokod/", block=A.PipelineBlock.A),
        niche_config=niche_config,
        pivot_decision=A.PivotDecision(
            needs_own_page=True,
            fanout_axes=[
                A.FanOutAxisEntry(axis_type=A.FanOutAxisType.DEFINITIONAL, reformulation="что такое промокод бетбум")
            ],
        ),
        a2_catalog=A.FlexibleSection(
            available=True, source="bbbold_serp_tool",
            data={"source_query": "betboom промокод", "clusters": []},
        ),
    )

    assert "a1_gsc_axes" in artifact.unavailable_sections
    assert "a7_vertices" in artifact.unavailable_sections
    assert artifact.a2_catalog.available is True
    assert artifact.niche_config.inputs_available.gsc_export is False


def test_block_a_rejects_wrong_block_tag():
    with pytest.raises(ValidationError):
        A.ArtifactMeta(page_slug="/x/", block="not_a_block")


def test_bold_family_fs_adjusted_cannot_exceed_fs():
    with pytest.raises(ValidationError):
        A.BoldFamilyRow(
            parent_phrase="x", family_size=3, max_domains=1, total_uses_g=1, total_uses_y=1,
            fs=10.0, fs_adjusted=20.0, primary_h2="H2-1",
        )


def test_citation_group_row_n_words_mismatch_rejected():
    with pytest.raises(ValidationError):
        A.BlockA3CitationGroups(
            top_bigrams=[A.CitationGroupRow(phrase="a b c", n_words=3, impr_sum=1)],
            top_trigrams=[],
        )


# ---------------------------------------------------------------------------
# Block B — реальные примеры 5.1h (Decision Support) и baseline (5.1d)
# ---------------------------------------------------------------------------


def test_block_b_decision_support_real_example():
    when_not = B.WhenNotToTakeSpec(
        bullet_points=[
            "Старые клиенты — промокоды действуют только при первичной регистрации.",
            "Без идентификации — без подтверждения личности через ЦУПИС фрибет не зачислится.",
            "Ставка с коэффициентом < 1.4 — фрибет потребует ставки от 100 ₽ с коэффициентом не ниже 1.4.",
            "Уже активирован другой бонус — промокоды Фонбет не суммируются с приветственными бонусами.",
        ]
    )
    assert when_not.has_generic_wording is False

    scenario_table = B.ScenarioTableSpec(
        rows=[
            B.ScenarioTableRow(
                situation="Новый клиент, регистрация на сайте",
                recommendation="VBRSPORT (партнёрский)",
                reason="Даёт фрибет до 15 000 ₽ vs 1 500 ₽ у FBET по умолчанию",
            ),
            B.ScenarioTableRow(
                situation="Регистрация через приложение Fonbet",
                recommendation="FBET (официальный)",
                reason="Партнёрский код в приложении не активируется, только в браузере",
            ),
            B.ScenarioTableRow(
                situation="Регистрация без идентификации",
                recommendation="Отложить активацию",
                reason="Фрибет зачислится только после прохождения ЦУПИС",
            ),
            B.ScenarioTableRow(
                situation="Готов к идентификации сразу",
                recommendation="NEWFON или FON15",
                reason="Альтернативные коды дают аналогичный фрибет до 15 000 ₽",
            ),
            B.ScenarioTableRow(
                situation="Игрок без интереса к ставкам с коэф >= 1.4",
                recommendation="Не активировать промокод",
                reason="Фрибет требует ставки с коэф >= 1.4, иначе сгорит",
            ),
        ]
    )
    assert len(scenario_table.rows) == 5

    artifact = B.BlockBArtifact(
        meta=B.ArtifactMeta(page_slug="/bk/fonbet/promokod/", block=B.PipelineBlock.B),
        skeleton=[
            B.SkeletonRow(
                number=1, heading="Что такое промокод Фонбет", axis_class=B.AxisClass1_4h.MANDATORY_H2,
                formula=B.PassageFormula.F1, impr_pct=15.0, role=B.SkeletonSectionRole.CONTENT,
            ),
            B.SkeletonRow(
                number=2, heading="Когда промокод Фонбет не подходит",
                role=B.SkeletonSectionRole.DECISION_WHEN_NOT,
            ),
            B.SkeletonRow(
                number=3, heading="Какой промокод Фонбет выбрать: таблица сценариев",
                role=B.SkeletonSectionRole.DECISION_SCENARIOS,
            ),
        ],
        validation=B.SkeletonMatrixValidation(
            v4_structural_balance=B.V4StructuralBalance(
                definitional_count=1, catalog_with_f7_table_count=1, procedural_count=1,
                conditional_count=1, keep_conversion_count=2, niche_differentiator_count=1,
            )
        ),
        decision_support_5_1h=B.DecisionSupportBlocks(
            when_not_to_take=when_not, scenario_table=scenario_table
        ),
    )
    assert artifact.exact_duplicate_headings == []


def test_block_b_detects_exact_duplicate_headings_without_raising():
    artifact = B.BlockBArtifact(
        meta=B.ArtifactMeta(page_slug="/x/", block=B.PipelineBlock.B),
        skeleton=[
            B.SkeletonRow(number=1, heading="Что такое промокод"),
            B.SkeletonRow(number=2, heading="что такое промокод"),  # дубль, другой регистр
        ],
        validation=B.SkeletonMatrixValidation(
            v4_structural_balance=B.V4StructuralBalance(
                definitional_count=0, catalog_with_f7_table_count=0, procedural_count=0,
                conditional_count=0, keep_conversion_count=0, niche_differentiator_count=0,
            )
        ),
    )
    # Гейт B->C должен уметь найти дубль, не потеряв возможность сконструировать артефакт
    assert artifact.exact_duplicate_headings == ["что такое промокод"]


# ---------------------------------------------------------------------------
# Block C — реальный title/meta пример из 4.1c/4.1e и снипет-скор формула (9.1c)
# ---------------------------------------------------------------------------


def test_block_c_title_length_property_matches_real_examples():
    short_title = "Фрибет Фонбет 15000 рублей за регистрацию — апрель 2026"
    long_title = short_title + " для новых и старых клиентов легально"

    artifact_short = _make_minimal_block_c(title=short_title)
    artifact_long = _make_minimal_block_c(title=long_title)

    # Не должно кидать исключение независимо от длины (informational property)
    assert isinstance(artifact_short.title_length_ok_4_1e, bool)
    assert isinstance(artifact_long.title_length_ok_4_1e, bool)
    # Конкретно: короткий пример документа (56 симв.) НЕ проходит норму 60-70 (4.1e)
    assert len(short_title) < 60
    assert artifact_short.title_length_ok_4_1e is False


def _make_minimal_block_c(title: str) -> "C.BlockCArtifact":
    return C.BlockCArtifact(
        meta=C.ArtifactMeta(page_slug="/bk/fonbet/promokod/", block=C.PipelineBlock.C),
        title=title,
        meta_description=(
            "Фрибет Фонбет 15000 ₽ — приветственный бонус для новых клиентов за "
            "регистрацию через ЕЦУПИС в апреле 2026. Кодовое слово VBRSPORT, начисление 24 часа."
        )[:160],
        h1="Фрибет Фонбет 15000 рублей за регистрацию",
        lead=C.LeadPassage(
            text=(
                "Фрибет без депозита в апреле 2026 дают 5 легальных БК России в сумме "
                "до 15 000 ₽ за регистрацию."
            ),
            contains_main_gsc_axis_anchor=True, numbers_count=4, brands_count=3,
        ),
        passages=[
            C.Passage(
                h2_ref="Что такое промокод Фонбет",
                formula_used=C.PassageFormula.F2,
                text="Промокод Фонбет — это код, который активирует фрибет за регистрацию.",
                audit=C.PassageAuditCriteria(
                    atomic_answer=C.AtomicAnswerCheck(
                        text="Фонбет даёт бездепозитный фрибет до 15 000 ₽.",
                        word_count=9, has_number_or_fact=True, has_brand=True,
                    ),
                    hook=C.HookCheck(is_required=True, present=True, hook_text="Но получить максимум удаётся не всем."),
                    bm25tp_anchor=C.Bm25TpAnchorCheck(
                        gsc_axis_ref="Фрибет", vertex_words_max_gap=2,
                        axis_word_distance_from_vertex=1, thematic_words_in_10w=7,
                    ),
                    snippet_sentence_score=C.SnippetSentenceScoreCheck(query_coverage=1.0, phrase_bonus=0.9),
                    antipattern=C.AntipatternCheck(),
                ),
            )
        ],
        faq=C.FaqBlock(
            questions=[
                C.FaqQuestion(question="Как получить промокод?", answer="Через форму регистрации."),
                C.FaqQuestion(question="Сколько действует фрибет?", answer="7 дней."),
                C.FaqQuestion(question="Нужен ли депозит?", answer="Нет, промокод бездепозитный."),
            ]
        ),
        technical_markers=C.TechnicalMarkersCheck(is_clean=True),
        page_level_antipattern=C.AntipatternCheck(),
    )


def test_snippet_sentence_score_formula_matches_9_1c():
    # Score = 0.8 * query_coverage + 0.2 * phrase_bonus (правило 9.1c)
    check = C.SnippetSentenceScoreCheck(query_coverage=1.0, phrase_bonus=1.0)
    assert check.score == 1.0
    check2 = C.SnippetSentenceScoreCheck(query_coverage=0.5, phrase_bonus=0.0)
    assert check2.score == pytest.approx(0.4)


# ---------------------------------------------------------------------------
# Block D — реальный триплет-пример и Disconnected Entity Check (3.4)
# ---------------------------------------------------------------------------


def test_block_d_triplet_and_page_roles_real_example():
    triplet = D.TripletRow(
        index=1, subject="Промокод Фонбет", canonical_entity="Промокод Фонбет",
        predicate="является", object="код для активации фрибета",
        triplet_type=D.TripletType.DEFINITION, ps=9, entity_confidence=8, mention_confidence=8,
        status=D.TripletStatus.ASSERTION, sentiment_polarity=D.SentimentPolarity.NEUTRAL,
        ud_pattern="nsubj + cop + root", mention_channels=[D.MentionChannel.TITLE, D.MentionChannel.CONTENT],
        heading_path="H2-1 Что такое", best_realization_form="Промокод Фонбет — это код...",
        verified_source=D.VerifiedSource.OSL,
    )
    assert triplet.is_high_ps is True

    # 3.4: Disconnected Entity Check — минимум 1 из {isAuthor, isPublisher, isReferencePage}
    roles_ok = D.PageRoles(entity_ref="Фонбет", is_publisher=True, is_reference_page=True)
    assert roles_ok.disconnected_entity_check_passed is True

    roles_demoted = D.PageRoles(entity_ref="Фонбет", is_implicit=True)
    assert roles_demoted.disconnected_entity_check_passed is False

    artifact = D.BlockDArtifact(
        meta=D.ArtifactMeta(page_slug="/bk/fonbet/promokod/", block=D.PipelineBlock.D),
        triplets=[triplet],
        page_roles=roles_ok,
    )
    assert artifact.unverified_triplets == []
    # high-PS (ps=9) с 2 каналами < 3 -> должен попасть в "не хватает каналов"
    assert artifact.high_ps_triplets_missing_channels == [triplet]


def test_block_d_rejects_duplicate_triplet_index():
    common_kwargs = dict(
        subject="X", canonical_entity="X", predicate="является", object="Y",
        triplet_type=D.TripletType.DEFINITION, ps=5, entity_confidence=5, mention_confidence=5,
        status=D.TripletStatus.SUPPORTING, sentiment_polarity=D.SentimentPolarity.NEUTRAL,
        ud_pattern="nsubj", heading_path="H2-1", best_realization_form="X — это Y",
    )
    with pytest.raises(ValidationError):
        D.BlockDArtifact(
            meta=D.ArtifactMeta(page_slug="/x/", block=D.PipelineBlock.D),
            triplets=[D.TripletRow(index=1, **common_kwargs), D.TripletRow(index=1, **common_kwargs)],
            page_roles=D.PageRoles(entity_ref="X", is_publisher=True),
        )


# ---------------------------------------------------------------------------
# Block E — реальные примеры 5.1g (vertex audit), 5.1i (scorecard), 9.6b (consensus)
# ---------------------------------------------------------------------------


def test_vertex_audit_5_1g_real_numbers_block_and_pass():
    # Первая версия: MISSING 7619 impr из 81714 ядра = 9.3% -> блокирует
    audit_v1 = E.VertexAudit(
        total_core_impr=81714,
        rows=[E.VertexAuditRow(vertex="как получить фонбет", impr_sum=7619, status=E.VertexAuditStatus.MISSING)],
    )
    assert audit_v1.missing_impr_pct == pytest.approx(9.32, abs=0.01)
    assert audit_v1.blocks_publication is True

    # После исправления: 0 MISSING -> не блокирует
    audit_v2 = E.VertexAudit(total_core_impr=81714, rows=[])
    assert audit_v2.blocks_publication is False


def test_consensus_check_9_6b_real_facts():
    check = E.ConsensusCheck(
        rows=[
            E.ConsensusCheckRow(
                fact="Идентификация через ЕЦУПИС", occurrences_in_top10=0,
                verdict=E.ConsensusVerdict.OUTSIDE_CONSENSUS, risk_level=E.ConsensusRiskLevel.UNIQUE_TRUST,
                action="Оставить, усиливает E-E-A-T", verified=True,
            ),
            E.ConsensusCheckRow(
                fact="Минимальный коэффициент ставки 1.50", occurrences_in_top10=2,
                verdict=E.ConsensusVerdict.PARTIAL_CONSENSUS, risk_level=E.ConsensusRiskLevel.HIGH,
                action="Верифицировать обязательно перед публикацией", verified=False,
            ),
            E.ConsensusCheckRow(
                fact="Лицензия ФНС", occurrences_in_top10=9,
                verdict=E.ConsensusVerdict.FULL_CONSENSUS, risk_level=E.ConsensusRiskLevel.LOW,
                action="Можно оставить", verified=False,
            ),
        ]
    )
    blocking = check.blocking_facts
    assert len(blocking) == 1
    assert blocking[0].fact == "Минимальный коэффициент ставки 1.50"


def test_score_based_audit_5_1i_real_scorecard():
    # Реальный scorecard из документа: L1=92 Very Strong, L2=84 Strong, L5=82 Strong
    assert E.classify_score(92) == E.QualityThreshold.VERY_STRONG
    assert E.classify_score(84) == E.QualityThreshold.STRONG
    assert E.classify_score(82) == E.QualityThreshold.STRONG
    assert E.classify_score(38) == E.QualityThreshold.CRITICAL

    audit = E.ScoreBasedAudit(
        layers=[
            E.LayerScore(layer=E.ScoreLayer.L1_STRUCTURE, score_pct=92),
            E.LayerScore(layer=E.ScoreLayer.L2_CHUNK, score_pct=84, top_issues=["2 обобщения без источника"]),
            E.LayerScore(layer=E.ScoreLayer.L5_PIPELINE, score_pct=82, top_issues=["Нет Decision Support H2"]),
            E.LayerScore(layer=E.ScoreLayer.L8_GEO, applicable=False),
        ]
    )
    assert audit.layers[0].status == E.QualityThreshold.VERY_STRONG
    assert audit.layers[3].status is None  # N/A для не-гео страницы
    assert audit.overall_score_pct == pytest.approx((92 + 84 + 82) / 3, abs=0.01)
    # L5 — целевой порог 80% (блокирующее), не 75% как у остальных слоёв
    assert audit.layers[2].target_pct == 80.0
    assert audit.layers[2].meets_target is True


def test_human_gate_publication_status_consistency():
    with pytest.raises(ValidationError):
        _make_minimal_block_e(
            publication_status=E.PublicationStatus.PUBLISHED,
            human_gate=E.HumanGate(status=E.HumanGateStatus.PENDING_VERIFICATION),
        )
    # Согласованное состояние — не должно кидать
    artifact = _make_minimal_block_e(
        publication_status=E.PublicationStatus.READY_BLOCKED,
        human_gate=E.HumanGate(
            status=E.HumanGateStatus.PENDING_VERIFICATION,
            blocking_fact_refs=["Минимальный коэффициент ставки 1.50"],
        ),
    )
    assert artifact.publication_status == E.PublicationStatus.READY_BLOCKED


def _make_minimal_block_e(*, publication_status, human_gate) -> "E.BlockEArtifact":
    return E.BlockEArtifact(
        meta=E.ArtifactMeta(page_slug="/bk/fonbet/promokod/", block=E.PipelineBlock.E),
        four_in_one_yandex_check=E.FourInOneYandexCheck(
            citation_groups=E.CitationGroupsAudit(rows=[]),
            bert_fields=E.BertFieldsCheck(
                fields=[
                    E.BertFieldCheck(field=f, text_excerpt="x", query_words_expected=["промокод"])
                    for f in E.BertField
                ]
            ),
            sentence_based=E.SentenceBasedCheck(has_single_sentence_with_all_query_words=True),
            title_formula=E.TitleFormulaCheck(
                title="Фрибет Фонбет 15000 рублей за регистрацию — апрель 2026",
                length_chars=56, brand_in_first_third=True, capital_letters_ratio=0.02,
            ),
        ),
        consensus_check=E.ConsensusCheck(rows=[]),
        freshness=E.FreshnessDates(
            byline_date=E.DateRef(raw_text="01.05.2026"),
            semantic_date=E.DateRef(raw_text="на май 2026 года"),
            last_significant_update=E.DateRef(raw_text="17.05.2026"),
            content_date=E.DateRef(raw_text="17.05.2026"),
        ),
        vertex_audit=E.VertexAudit(total_core_impr=81714, rows=[]),
        canonical_predicate_report=E.CanonicalPredicateReport(rows=[]),
        score_audit=E.ScoreBasedAudit(layers=[]),
        structural_baseline_checklist=E.StructuralBaselineChecklist(),
        publication_status=publication_status,
        human_gate=human_gate,
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
