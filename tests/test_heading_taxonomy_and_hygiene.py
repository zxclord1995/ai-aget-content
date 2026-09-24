"""
Тесты доработки H (мелкие связанные правила): 2.8c (метазачины/статистика
запросов), 9.1d (Answer Type Taxonomy), 1.4m (IGS Function Types), 9.9b
(T_plural_context).

Запуск: cd "AI agent content" && python3 -m pytest tests/ -v
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_e import heading_taxonomy as HT  # noqa: E402
from agents.block_e import plural_bridge as PB  # noqa: E402
from agents.block_e import text_hygiene as TH  # noqa: E402


# ---------------------------------------------------------------------------
# 2.8c — text_hygiene.py
# ---------------------------------------------------------------------------


def test_find_metazachins_detects_query_as_analytics_object():
    text = 'Запрос "промокод фонбет" набирают очень часто в поисковых системах.'
    found = TH.find_metazachins(text)
    assert len(found) == 1


def test_find_metazachins_clean_text_returns_empty():
    text = "Промокод BetBoom даёт фрибет 10000 рублей новым игрокам при регистрации."
    assert TH.find_metazachins(text) == []


def test_find_query_stats_detects_search_volume_numbers():
    # Два паттерна ("N раз в месяц" и "набирают N") законно перекрываются на
    # одной и той же фразе — это ожидаемое поведение, не баг: оба паттерна
    # независимо валидны и текст всё равно должен блокироваться.
    text = 'Запрос "промокод фонбет" набирают 650 раз в месяц в Яндексе.'
    found = TH.find_query_stats(text)
    assert len(found) >= 1
    assert any("650" in f for f in found)


def test_find_query_stats_clean_text_returns_empty():
    text = "Фрибет начисляется в течение 24 часов после подтверждения номера телефона."
    assert TH.find_query_stats(text) == []


def test_count_quoted_keywords_counts_quoted_phrases():
    text = 'Используйте промокод «SPORTS» или «LUXURY» для получения бонуса.'
    assert TH.count_quoted_keywords(text) == 2


def test_count_quoted_keywords_no_quotes():
    assert TH.count_quoted_keywords("Промокод BetBoom без кавычек в тексте.") == 0


def test_find_stop_words_detects_kancelyarit():
    text = "Это безусловно способствует росту доверия, что необходимо отметить отдельно."
    found = TH.find_stop_words(text)
    assert len(found) == 3  # безусловно, способствует, необходимо отметить


def test_find_stop_words_clean_text_returns_empty():
    assert TH.find_stop_words("Промокод активирует фрибет 10000 рублей за регистрацию.") == []


def test_find_formal_conclusion_detects_taким_образом_and_podvodya_itog():
    text = "Таким образом, промокод выгоден новичкам. Подводя итог, выбор очевиден."
    found = TH.find_formal_conclusion(text)
    assert len(found) == 2


def test_find_formal_conclusion_clean_text_returns_empty():
    assert TH.find_formal_conclusion("Если выбираете букмекера, начните с проверки лицензии.") == []


# ---------------------------------------------------------------------------
# 9.1d — heading_taxonomy.classify_answer_type
# ---------------------------------------------------------------------------


def test_classify_answer_type_definition():
    assert HT.classify_answer_type("Что такое промокод BetBoom") == HT.AnswerType.DEFINITION


def test_classify_answer_type_process_step_modal():
    assert HT.classify_answer_type("Как активировать промокод BetBoom") == HT.AnswerType.PROCESS_STEP_MODAL


def test_classify_answer_type_numerical_fact():
    assert HT.classify_answer_type("Сколько составляет размер фрибета") == HT.AnswerType.NUMERICAL_FACT


def test_classify_answer_type_cause_explanation():
    assert HT.classify_answer_type("Почему промокод не работает") == HT.AnswerType.CAUSE_EXPLANATION


def test_classify_answer_type_comparison():
    assert HT.classify_answer_type("Сравнение промокодов BetBoom и Фонбет") == HT.AnswerType.COMPARISON


def test_classify_answer_type_fallback_description():
    assert HT.classify_answer_type("Бонусная программа BetBoom") == HT.AnswerType.DESCRIPTION


# ---------------------------------------------------------------------------
# 1.4m — heading_taxonomy.classify_igs_function
# ---------------------------------------------------------------------------


def test_classify_igs_function_mechanics():
    assert HT.classify_igs_function("Как получить бонус за регистрацию") == HT.IgsFunction.MECHANICS


def test_classify_igs_function_diagnostics():
    assert HT.classify_igs_function("Почему промокод не сработал") == HT.IgsFunction.DIAGNOSTICS


def test_classify_igs_function_constraints():
    assert HT.classify_igs_function("Условия отыгрыша бонуса") == HT.IgsFunction.CONSTRAINTS


def test_classify_igs_function_plural_bridge_marker_overrides():
    # Даже заголовок с явным "как" -> MECHANICS должен уступить PLURAL_BRIDGE,
    # если в пассаже под ним найден шаблон 9.9b (has_plural_bridge_marker=True).
    result = HT.classify_igs_function("Как выбрать промокод", has_plural_bridge_marker=True)
    assert result == HT.IgsFunction.PLURAL_BRIDGE


def test_preferred_format_for_process_step_is_list_favored():
    assert HT.preferred_format_for(HT.AnswerType.PROCESS_STEP_MODAL) == "list_favored"


def test_preferred_format_for_definition_is_paragraph():
    assert HT.preferred_format_for(HT.AnswerType.DEFINITION) == "paragraph"


# ---------------------------------------------------------------------------
# 9.9b — plural_bridge.py
# ---------------------------------------------------------------------------


def test_find_plural_bridge_detects_template():
    text = "Промокод — один из способов получить бонус при регистрации в BetBoom."
    assert PB.has_plural_bridge(text) is True
    assert PB.find_plural_bridge(text) is not None


def test_find_plural_bridge_absent_in_plain_text():
    text = "BetBoom предлагает фрибет 10000 рублей новым игрокам после регистрации."
    assert PB.has_plural_bridge(text) is False
    assert PB.find_plural_bridge(text) is None
