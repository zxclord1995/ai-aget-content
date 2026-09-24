"""
title_h2_alignment.py — код-валидатор Ф28 (SPEC-перестройка legalbet-text, §6C):
Title, H1 и состав блоков должны описывать один и тот же объём темы.

Метод: слова Title длиной >=4 символов, отсутствующие в H1 (после отсечения
бренд-суффикса за "|"), считаются "сужающими маркерами" — кандидатами на то, что
Title обещает более узкую тему, чем H1. Если такой маркер не встречается ни в
одном content-H2, тема, вынесенная в Title, реально не раскрыта в структуре —
это и есть расхождение из Ф28 (эталон: Title "промокод ... для старых
пользователей" при странице, где для действующих игроков один абзац).

Чисто лексическая проверка (буквальное вхождение слова), без морфологии и без
LLM — намеренное упрощение: ложноотрицательные случаи (маркер выражен другой
словоформой в H2) не ловятся, но ложноположительных с меньшей вероятностью
(слово либо буквально есть в структуре, либо честно помечено как непокрытое).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_e as E

_WORD_RE = re.compile(r"[a-zа-яё]+", re.IGNORECASE)
_MIN_MARKER_LEN = 4

# Частые служебные/общие слова, которые не несут сужения темы, даже при длине >=4 —
# без них почти любой Title даёт ложные "сужающие маркеры" на предлогах-связках,
# годах и общих словах кластера. Список не исчерпывающий (тот же принцип, что
# _RISK_COUNT_NOUNS в hallucination_audit.py — расширяется по находкам на прогонах).
_STOP_MARKERS = frozenset({
    "года", "году", "этом", "этот", "этой", "всех", "всей", "весь", "любой", "какой",
    "какая", "какие", "либо", "только", "после", "перед", "также", "более", "менее",
})


def _content_words(text: str) -> set[str]:
    return {w.lower() for w in _WORD_RE.findall(text) if len(w) >= _MIN_MARKER_LEN}


def check_title_scope_alignment(
    title: str, h1: str, content_headings: list[str]
) -> "E.TitleAlignmentCheck":
    title_main = title.split("|", 1)[0]  # бренд-суффикс "... | Legalbet" не участвует в сужении
    title_words = _content_words(title_main) - _STOP_MARKERS
    h1_words = _content_words(h1)

    narrowing_markers = sorted(title_words - h1_words)
    if not narrowing_markers:
        return E.TitleAlignmentCheck()

    headings_text = " ".join(content_headings).lower()
    uncovered = [m for m in narrowing_markers if m not in headings_text]

    return E.TitleAlignmentCheck(narrowing_markers=narrowing_markers, uncovered_markers=uncovered)
