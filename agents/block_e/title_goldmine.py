"""
title_goldmine.py — код-валидатор E.1/4.1e: Title-формула под Яндекс. Три
countable-проверки: длина 60-70 симв., бренд в первой трети, доля заглавных букв
(AvgTitleCapitalLettersRatio [1085] — штраф за ВСЁ-КАПС).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_e as E


def _capital_letters_ratio(text: str) -> float:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return 0.0
    capitals = [c for c in letters if c.isupper()]
    return round(len(capitals) / len(letters), 4)


def build_title_formula_check(title: str, brand: str) -> "E.TitleFormulaCheck":
    first_third_len = max(1, len(title) // 3)
    first_third = title[:first_third_len].lower()
    brand_in_first_third = bool(brand) and brand.lower() in first_third

    return E.TitleFormulaCheck(
        title=title, length_chars=len(title), brand_in_first_third=brand_in_first_third,
        capital_letters_ratio=_capital_letters_ratio(title),
    )
