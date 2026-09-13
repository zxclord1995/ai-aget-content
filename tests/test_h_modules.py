"""
Тесты H-модулей: text_hygiene, heading_taxonomy, plural_bridge.
Запуск: cd "AI agent content" && python3 -m pytest tests/test_h_modules.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_e import text_hygiene, heading_taxonomy, plural_bridge  # noqa: E402


# ---------------------------------------------------------------------------
# text_hygiene — find_metazachins (подкатегория 5.1)
# ---------------------------------------------------------------------------


def test_metazachin_exact_pattern():
    text = "Запрос «как активировать фрибет» набирают более 5000 раз в месяц."
    assert len(text_hygiene.find_metazachins(text)) > 0


def test_metazachin_tocniy_zapros():
    text = "Точный запрос — один из самых популярных в нише."
    assert len(text_hygiene.find_metazachins(text)) > 0


def test_metazachin_variations():
    text = "В вариациях запроса стоит учитывать сезонность."
    assert len(text_hygiene.find_metazachins(text)) > 0


def test_metazachin_negative():
    text = "Чтобы активировать фрибет, нужно выполнить несколько простых шагов."
    assert len(text_hygiene.find_metazachins(text)) == 0


# ---------------------------------------------------------------------------
# text_hygiene — find_query_stats (подкатегория 5.2)
# ---------------------------------------------------------------------------


def test_query_stats_monthly():
    text = "Этот запрос встречается около 10 000 раз в месяц."
    assert len(text_hygiene.find_query_stats(text)) > 0


def test_query_stats_nabirayut():
    text = "Набирают около 5000 показов в месяц."
    assert len(text_hygiene.find_query_stats(text)) > 0


def test_query_stats_negative():
    text = "Фрибет составляет 10000 рублей для новых игроков."
    assert len(text_hygiene.find_query_stats(text)) == 0


# ---------------------------------------------------------------------------
# text_hygiene — count_quoted_keywords
# ---------------------------------------------------------------------------


def test_quoted_keyword_count_several():
    text = 'Запросы «как активировать», «промокод BetBoom», «бонус» популярны.'
    assert text_hygiene.count_quoted_keywords(text) == 3


def test_quoted_keyword_count_zero():
    text = "Фрибет выдаётся новым игрокам без депозита."
    assert text_hygiene.count_quoted_keywords(text) == 0


# ---------------------------------------------------------------------------
# heading_taxonomy — classify_answer_type (9.1d)
# ---------------------------------------------------------------------------


def test_answer_type_cause():
    assert text_hygiene.find_metazachins.__doc__ is not None  # sanity
    result = heading_taxonomy.classify_answer_type("Почему не сработал фрибет?")
    assert result == heading_taxonomy.AnswerType.CAUSE_EXPLANATION


def test_answer_type_comparison():
    result = heading_taxonomy.classify_answer_type("BetBoom vs Фонбет: что выбрать")
    assert result == heading_taxonomy.AnswerType.COMPARISON


def test_answer_type_process():
    result = heading_taxonomy.classify_answer_type("Как активировать промокод")
    assert result == heading_taxonomy.AnswerType.PROCESS_STEP_MODAL


def test_answer_type_numerical():
    result = heading_taxonomy.classify_answer_type("Сколько составляет фрибет")
    assert result == heading_taxonomy.AnswerType.NUMERICAL_FACT


def test_answer_type_date():
    result = heading_taxonomy.classify_answer_type("Когда можно использовать фрибет")
    assert result == heading_taxonomy.AnswerType.DATE_TIME_FACT


def test_answer_type_location():
    result = heading_taxonomy.classify_answer_type("Где найти промокод")
    assert result == heading_taxonomy.AnswerType.LOCATION_FACT


def test_answer_type_list():
    result = heading_taxonomy.classify_answer_type("Виды бонусов в BetBoom")
    assert result == heading_taxonomy.AnswerType.LIST_SET_MEMBERSHIP


def test_answer_type_attribute():
    result = heading_taxonomy.classify_answer_type("Преимущества фрибета")
    assert result == heading_taxonomy.AnswerType.ATTRIBUTE_PROPERTY


def test_answer_type_definition():
    result = heading_taxonomy.classify_answer_type("Что такое фрибет")
    assert result == heading_taxonomy.AnswerType.DEFINITION


def test_answer_type_default():
    result = heading_taxonomy.classify_answer_type("Общие сведения о BetBoom")
    assert result == heading_taxonomy.AnswerType.DESCRIPTION


# ---------------------------------------------------------------------------
# heading_taxonomy — classify_igs_function (1.4m)
# ---------------------------------------------------------------------------


def test_igs_diagnostics():
    result = heading_taxonomy.classify_igs_function("Почему фрибет не сработал")
    assert result == heading_taxonomy.IgsFunction.DIAGNOSTICS


def test_igs_comparison():
    result = heading_taxonomy.classify_igs_function("Сравнение BetBoom и Фонбет")
    assert result == heading_taxonomy.IgsFunction.COMPARISON


def test_igs_constraints():
    result = heading_taxonomy.classify_igs_function("Условия активации фрибета")
    assert result == heading_taxonomy.IgsFunction.CONSTRAINTS


def test_igs_segmentation():
    result = heading_taxonomy.classify_igs_function("Для новых игроков BetBoom")
    assert result == heading_taxonomy.IgsFunction.SEGMENTATION


def test_igs_actuality():
    result = heading_taxonomy.classify_igs_function("Актуальные бонусы на сегодня")
    assert result == heading_taxonomy.IgsFunction.ACTUALITY


def test_igs_mechanics():
    result = heading_taxonomy.classify_igs_function("Как активировать фрибет")
    assert result == heading_taxonomy.IgsFunction.MECHANICS


def test_igs_definition():
    result = heading_taxonomy.classify_igs_function("Что такое фрибет")
    assert result == heading_taxonomy.IgsFunction.DEFINITION


def test_igs_plural_bridge_marker_overrides():
    result = heading_taxonomy.classify_igs_function(
        "Что такое фрибет", has_plural_bridge_marker=True
    )
    assert result == heading_taxonomy.IgsFunction.PLURAL_BRIDGE


# ---------------------------------------------------------------------------
# heading_taxonomy — preferred_format_for (9.1d matrix)
# ---------------------------------------------------------------------------


def test_preferred_format_process():
    result = heading_taxonomy.preferred_format_for(heading_taxonomy.AnswerType.PROCESS_STEP_MODAL)
    assert result == "list_favored"


def test_preferred_format_list():
    result = heading_taxonomy.preferred_format_for(heading_taxonomy.AnswerType.LIST_SET_MEMBERSHIP)
    assert result == "list_favored"


def test_preferred_format_definition():
    result = heading_taxonomy.preferred_format_for(heading_taxonomy.AnswerType.DEFINITION)
    assert result == "paragraph"


def test_preferred_format_unsupported():
    result = heading_taxonomy.preferred_format_for(heading_taxonomy.AnswerType.UNSUPPORTED)
    assert result == "no_answer"


# ---------------------------------------------------------------------------
# plural_bridge — find_plural_bridge / has_plural_bridge (9.9b)
# ---------------------------------------------------------------------------


def test_plural_bridge_one_from():
    text = "Фрибет — один из 5 популярных бонусов букмекерских контор."
    assert plural_bridge.find_plural_bridge(text) is not None
    assert plural_bridge.has_plural_bridge(text) is True


def test_plural_bridge_ona_iz():
    text = "Промокод — одна из действующих акций BetBoom на август 2026."
    assert plural_bridge.find_plural_bridge(text) is not None


def test_plural_bridge_with_dash():
    text = "Фрибет — один из 10+ бонусов для новых игроков."
    assert plural_bridge.find_plural_bridge(text) is not None


def test_plural_bridge_negative():
    text = "Фрибет выдаётся всем новым игрокам без исключения."
    assert plural_bridge.find_plural_bridge(text) is None
    assert plural_bridge.has_plural_bridge(text) is False
