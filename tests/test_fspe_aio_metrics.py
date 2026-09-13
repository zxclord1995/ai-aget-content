"""
Тесты доработки E/F (FSPE/AIO метрики, Часть 9.12/9.13): CC.1, AIO.2, AIO.3,
GSC.1, FSM.1 — 5 из 9 метрик, для которых у пайплайна есть реальные данные без
новой инфраструктуры (см. docstring fspe_aio_metrics.py про остальные 4).

Запуск: cd "AI agent content" && python3 -m pytest tests/ -v
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_a import collector_serp as CS  # noqa: E402
from agents.block_e import fspe_aio_metrics as FAM  # noqa: E402
from schemas import block_e as E  # noqa: E402


def _consensus_row(verdict: "E.ConsensusVerdict") -> "E.ConsensusCheckRow":
    return E.ConsensusCheckRow(
        fact="факт", occurrences_in_top10=5, verdict=verdict,
        risk_level=E.ConsensusRiskLevel.LOW, action="publish", verified=False,
    )


# ---------------------------------------------------------------------------
# CC.1 — Consensus Compliance
# ---------------------------------------------------------------------------


def test_cc1_all_full_consensus_passes():
    rows = [_consensus_row(E.ConsensusVerdict.FULL_CONSENSUS) for _ in range(5)]
    result = FAM.compute_cc1(rows)
    assert result.value == 1.0
    assert result.passed is True


def test_cc1_below_norm_fails():
    rows = [_consensus_row(E.ConsensusVerdict.FULL_CONSENSUS)] + [
        _consensus_row(E.ConsensusVerdict.OUTSIDE_CONSENSUS) for _ in range(4)
    ]
    result = FAM.compute_cc1(rows)
    assert result.value == 0.2
    assert result.passed is False


def test_cc1_partial_consensus_not_counted_as_compliant():
    # PARTIAL_CONSENSUS по названию — не консенсус БОЛЬШИНСТВА, поэтому не
    # засчитывается в числитель CC.1 (осознанный выбор, см. docstring).
    rows = [_consensus_row(E.ConsensusVerdict.PARTIAL_CONSENSUS) for _ in range(3)]
    result = FAM.compute_cc1(rows)
    assert result.value == 0.0
    assert result.passed is False


def test_cc1_no_facts_returns_none():
    result = FAM.compute_cc1([])
    assert result.value is None
    assert result.passed is None


# ---------------------------------------------------------------------------
# AIO.2 — Sub-question Coverage
# ---------------------------------------------------------------------------


def test_aio2_all_paa_covered_passes():
    paa_rows = [
        {"question": "Как получить промокод", "target_h2_or_faq": "Как активировать промокод BetBoom"},
        {"question": "Сколько составляет фрибет", "target_h2_or_faq": "Размер фрибета"},
    ]
    result = FAM.compute_aio2(
        paa_rows, skeleton_headings=["Как активировать промокод BetBoom", "Размер фрибета"], faq_questions=[],
    )
    assert result.value == 1.0
    assert result.passed is True


def test_aio2_uncovered_paa_fails():
    paa_rows = [{"question": "Как получить промокод", "target_h2_or_faq": "Заголовок которого нет"}]
    result = FAM.compute_aio2(paa_rows, skeleton_headings=["Другой заголовок"], faq_questions=[])
    assert result.value == 0.0
    assert result.passed is False


def test_aio2_matches_via_faq_questions_too():
    paa_rows = [{"question": "Нужна ли верификация", "target_h2_or_faq": "Нужна ли верификация для промокода?"}]
    result = FAM.compute_aio2(
        paa_rows, skeleton_headings=[], faq_questions=["Нужна ли верификация для промокода?"],
    )
    assert result.value == 1.0


def test_aio2_no_paa_data_returns_none():
    result = FAM.compute_aio2([], skeleton_headings=["H2"], faq_questions=[])
    assert result.value is None
    assert result.passed is None


# ---------------------------------------------------------------------------
# AIO.3 — Grounding Readiness Score
# ---------------------------------------------------------------------------


def test_aio3_number_and_source_in_first_50_words_is_ready():
    chunk = "По данным официального оператора, фрибет составляет 10000 рублей для новых игроков после регистрации."
    result = FAM.compute_aio3([chunk], is_ymyl=True)
    assert result.value == 1.0
    assert result.passed is True


def test_aio3_number_without_source_reference_not_ready():
    chunk = "Фрибет составляет 10000 рублей для новых игроков после регистрации в личном кабинете."
    result = FAM.compute_aio3([chunk], is_ymyl=True)
    assert result.value == 0.0
    assert result.passed is False


def test_aio3_ymyl_norm_stricter_than_general():
    chunk_ready = "Согласно правилам оператора, бонус составляет 5000 рублей."
    chunk_not_ready = "Бонус выдаётся новым игрокам после первого пополнения счёта без ссылки на правила."
    result = FAM.compute_aio3([chunk_ready, chunk_not_ready], is_ymyl=False)
    assert result.value == 0.5
    assert result.norm == 0.60
    assert result.passed is False  # 0.5 < 0.60


def test_aio3_no_chunks_returns_none():
    result = FAM.compute_aio3([], is_ymyl=True)
    assert result.value is None


# ---------------------------------------------------------------------------
# GSC.1 — GSC Cluster Coverage
# ---------------------------------------------------------------------------


def test_gsc1_covered_group_passes_on_pillar():
    vertices = [{"vertex": "v1", "n_queries": 5, "primary_h2": "Как активировать промокод"}]
    result = FAM.compute_gsc1(vertices, content_headings=["Как активировать промокод"], applicable=True)
    assert result.value == 1.0
    assert result.passed is True


def test_gsc1_uncovered_group_fails_on_pillar():
    vertices = [{"vertex": "v1", "n_queries": 5, "primary_h2": "Заголовок без пассажа"}]
    result = FAM.compute_gsc1(vertices, content_headings=["Другой заголовок"], applicable=True)
    assert result.value == 0.0
    assert result.passed is False


def test_gsc1_not_applicable_on_niche_returns_none_passed_but_computes_value():
    vertices = [{"vertex": "v1", "n_queries": 5, "primary_h2": "Заголовок без пассажа"}]
    result = FAM.compute_gsc1(vertices, content_headings=["Другой заголовок"], applicable=False)
    assert result.value == 0.0  # значение по-прежнему считается — информативно
    assert result.passed is None  # но норма не судит niche-страницы


def test_gsc1_groups_below_3_queries_excluded():
    vertices = [{"vertex": "v1", "n_queries": 2, "primary_h2": "H2"}]
    result = FAM.compute_gsc1(vertices, content_headings=[], applicable=True)
    assert result.value is None  # нет ни одной группы >=3 запросов


# ---------------------------------------------------------------------------
# FSM.1 — FS Mirror Coverage
# ---------------------------------------------------------------------------


def test_match_fs_to_heading_picks_best_word_overlap():
    fs_row = {"query": "промокод бетбум 2026", "snippet_text": "Промокод BetBoom даёт фрибет 10000 рублей."}
    content_rows = [
        {"heading": "Промокод BetBoom на сегодня", "axis_keywords": []},
        {"heading": "Совершенно другой раздел", "axis_keywords": []},
    ]
    match = FAM.match_fs_to_heading(fs_row, content_rows)
    assert match is not None
    assert match["heading"] == "Промокод BetBoom на сегодня"


def test_match_fs_to_heading_none_when_no_overlap():
    fs_row = {"query": "совсем другое", "snippet_text": "Ничего общего с заголовками"}
    content_rows = [{"heading": "Промокод BetBoom", "axis_keywords": []}]
    assert FAM.match_fs_to_heading(fs_row, content_rows) is None


def test_fsm1_all_fs_mirrored_gives_value_1():
    fs_rows = [
        {"query": "промокод бетбум", "snippet_text": "Промокод бетбум — это код для фрибета 10000 рублей."},
    ]
    content_rows = [{"heading": "Промокод бетбум на сегодня", "axis_keywords": []}]
    passages = {"Промокод бетбум на сегодня": "Промокод бетбум даёт фрибет 10000 рублей новым игрокам."}
    result = FAM.compute_fsm1(fs_rows, content_rows, passages)
    assert result.value == 1.0
    assert result.passed is True
    assert result.norm == 1.00


def test_fsm1_no_mirror_when_matched_passage_lacks_number_in_head():
    fs_rows = [{"query": "промокод бетбум", "snippet_text": "Промокод бетбум даёт фрибет игрокам."}]
    content_rows = [{"heading": "Промокод бетбум на сегодня", "axis_keywords": []}]
    passages = {"Промокод бетбум на сегодня": "Промокод бетбум выдаётся новым игрокам без каких-либо чисел в начале."}
    result = FAM.compute_fsm1(fs_rows, content_rows, passages)
    assert result.value == 0.0
    assert result.passed is False


def test_fsm1_unmatched_fs_counts_as_not_mirrored():
    fs_rows = [{"query": "совсем другой запрос", "snippet_text": "Ничего общего"}]
    content_rows = [{"heading": "Промокод бетбум", "axis_keywords": []}]
    passages = {"Промокод бетбум": "Промокод бетбум даёт фрибет 10000 рублей."}
    result = FAM.compute_fsm1(fs_rows, content_rows, passages)
    assert result.value == 0.0


def test_fsm1_no_fs_rows_returns_none():
    result = FAM.compute_fsm1([], [{"heading": "H2", "axis_keywords": []}], {})
    assert result.value is None
    assert result.passed is None


def test_fsm1_no_content_rows_returns_zero_fail():
    result = FAM.compute_fsm1([{"query": "q", "snippet_text": "s"}], [], {})
    assert result.value == 0.0
    assert result.passed is False


# ---------------------------------------------------------------------------
# A.13 — collector_serp.classify_fs_format / featured_snippet_rows (вход FSM.1)
# ---------------------------------------------------------------------------


def test_classify_fs_format_detects_table_by_separator():
    assert CS.classify_fs_format("Промокод | Сумма | Срок\nBETBOOM | 10000 ₽ | 7 дней") == "table"


def test_classify_fs_format_detects_bullet_list():
    assert CS.classify_fs_format("Как получить:\n- зарегистрироваться\n- ввести промокод") == "list"


def test_classify_fs_format_detects_numbered_list():
    assert CS.classify_fs_format("1. Регистрация\n2. Промокод\n3. Депозит") == "list"


def test_classify_fs_format_detects_definition():
    assert CS.classify_fs_format("Промокод BetBoom — это код для активации фрибета.") == "definition"


def test_classify_fs_format_detects_algorithm_by_keyword():
    assert CS.classify_fs_format("Чтобы активировать промокод, выполните следующие действия.") == "algorithm"


def test_classify_fs_format_returns_none_when_no_pattern_matches():
    assert CS.classify_fs_format("Короткая фраза без опознаваемой структуры") is None


def test_classify_fs_format_returns_none_for_empty_text():
    assert CS.classify_fs_format("") is None


def _serp_row(*, query="q", domain="d.ru", text_bold="Промокод — это код.", is_featured=True) -> "CS.SerpSnippetRow":
    return CS.SerpSnippetRow(
        query=query, position=1, url="https://d.ru/x", domain=domain, base_domain=domain,
        title_bold=None, text_bold=text_bold, is_featured=is_featured,
    )


def test_featured_snippet_rows_filters_only_is_featured():
    rows = [_serp_row(is_featured=True), _serp_row(is_featured=False)]
    result = CS.featured_snippet_rows(rows)
    assert len(result) == 1


def test_featured_snippet_rows_skips_featured_without_text():
    rows = [_serp_row(is_featured=True, text_bold=None)]
    assert CS.featured_snippet_rows(rows) == []


def test_featured_snippet_rows_includes_fs_format_and_impr_defaults_to_zero():
    rows = [_serp_row(query="промокод бетбум", text_bold="Промокод бетбум — это код для фрибета.")]
    result = CS.featured_snippet_rows(rows)
    assert result[0]["query"] == "промокод бетбум"
    assert result[0]["fs_format"] == "definition"
    assert result[0]["impr"] == 0  # досчитывается в pipeline.py из GSC, не здесь
