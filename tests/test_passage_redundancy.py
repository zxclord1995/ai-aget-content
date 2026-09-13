"""
Тесты agents/block_c/redundancy.py — кросс-пассажное дублирование тезисов.
Запуск: cd "AI agent content" && python3 -m pytest tests/test_passage_redundancy.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_c import redundancy  # noqa: E402


def test_distinct_sections_are_clean():
    segments = {
        "H2: Как получить фрибет": "Новый игрок получает фрибет 10000 рублей после регистрации и "
        "первого депозита от 100 рублей. Бонус зачисляется в течение суток на отдельный счёт.",
        "H2: Как отыграть бонус": "Отыгрыш идёт с коэффициентом 3.0 и выше в течение 14 дней. "
        "Ставки на экспресс из трёх событий засчитываются полностью.",
        "FAQ: Нужен ли промокод": "Промокод вводить не нужно — предложение активируется автоматически "
        "при создании аккаунта через кнопку регистрации.",
    }
    report = redundancy.build_redundancy_report(segments)
    assert report.is_clean
    assert report.redundant_pairs == []
    assert report.duplicate_sentences == []


def test_repeated_thesis_across_two_h2_is_flagged():
    shared = (
        "Новый игрок получает фрибет десять тысяч рублей после регистрации и первого "
        "депозита от ста рублей на игровой счёт букмекерской конторы"
    )
    segments = {
        "H2: Условия акции": shared + ". Срок действия предложения ограничен одной неделей.",
        "H2: Как активировать": shared + ". Активация проходит в личном кабинете после входа.",
        "FAQ: Другой вопрос": "Служба поддержки работает круглосуточно в чате и по электронной почте.",
    }
    report = redundancy.build_redundancy_report(segments)
    assert not report.is_clean
    pair = report.redundant_pairs[0]
    assert {pair.label_a, pair.label_b} == {"H2: Условия акции", "H2: Как активировать"}
    assert pair.containment >= 0.30


def test_verbatim_duplicate_sentence_across_sections():
    sentence = "Фрибет начисляется в течение двадцати четырёх часов после подтверждения номера телефона."
    segments = {
        "H2: Сроки зачисления": f"Бонус зависит от способа регистрации. {sentence}",
        "FAQ: Когда придёт фрибет": f"{sentence} Проверить статус можно в разделе бонусы.",
        "H2: Прочее": "Максимальная сумма ставки фрибетом не ограничена дополнительными правилами.",
    }
    report = redundancy.build_redundancy_report(segments)
    assert any(
        set(d.labels) == {"H2: Сроки зачисления", "FAQ: Когда придёт фрибет"}
        for d in report.duplicate_sentences
    )


def test_short_sentences_and_empty_segments_do_not_false_positive():
    segments = {
        "H2: A": "Это выгодно. Это удобно.",
        "H2: B": "Это выгодно. Это надёжно.",
        "H2: C": "",
    }
    report = redundancy.build_redundancy_report(segments)
    assert report.duplicate_sentences == []
