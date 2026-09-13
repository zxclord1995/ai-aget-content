"""
freshness_dates.py — код-валидатор F-LEAK-1/2/3 (5 типов дат Google).

Честная оговорка про byline_date/footer_date: это HTML-метаданные, которые
проставляет CMS/шаблон публикации, а не сам контентный пайплайн (A-D артефакты
описывают текст, который БУДЕТ опубликован, не уже опубликованную страницу).
Для первой публикации разумное и явно задокументированное допущение — CMS
проставит bylineDate = footerDate = дата генерации артефакта (contentDate);
для повторного прохода (significant update, 90 дней) это поле должен передавать
вызывающий код пайплайна публикации (не построено на этом этапе — ТЗ раздел 8
"Публикационные интеграции" отдельным этапом).

semanticDate — единственное поле, которое реально извлекается кодом из текста:
явные даты формата "на <месяц> <год> года" / "по состоянию на <день> <месяц> <год>".
"""

from __future__ import annotations

import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_e as E

_MONTHS_RU: dict[str, int] = {
    # Родительный падеж ("22 апреля 2026") И именительный/винительный ("на май 2026
    # года") — оба реально встречаются в примерах правила F-LEAK-2, а не только один.
    "января": 1, "январь": 1, "февраля": 2, "февраль": 2, "марта": 3, "март": 3,
    "апреля": 4, "апрель": 4, "мая": 5, "май": 5, "июня": 6, "июнь": 6,
    "июля": 7, "июль": 7, "августа": 8, "август": 8, "сентября": 9, "сентябрь": 9,
    "октября": 10, "октябрь": 10, "ноября": 11, "ноябрь": 11, "декабря": 12, "декабрь": 12,
}
# Длинные формы первыми, чтобы альтернация не останавливалась на префиксе короче.
_MONTH_ALT = "|".join(sorted(_MONTHS_RU, key=len, reverse=True))
_SEMANTIC_DATE_RE = re.compile(
    rf"(?:по состоянию на|на)\s+(?:(\d{{1,2}})\s+)?({_MONTH_ALT})\s+(\d{{4}})\s*(?:года)?",
    re.IGNORECASE,
)
_ATTRIBUTION_TRIGGER_RE = re.compile(
    r"(?:по данным|согласно|по официальной формулировке)", re.IGNORECASE
)


def find_semantic_date(text: str) -> "E.DateRef | None":
    match = _SEMANTIC_DATE_RE.search(text)
    if not match:
        return None
    day_str, month_name, year_str = match.groups()
    month = _MONTHS_RU[month_name.lower()]
    day = int(day_str) if day_str else 1
    try:
        value = date(int(year_str), month, day)
    except ValueError:
        value = None
    return E.DateRef(value=value, raw_text=match.group(0))


def find_content_attributions(text: str, max_len: int = 60) -> list[str]:
    """
    Каждый триггер ("по данным", "согласно", ...) — начало отдельной атрибуции;
    граница атрибуции — начало СЛЕДУЮЩЕГО триггера/предложения/max_len символов,
    а не жадный [^.,;]+ (который склеивал бы "по данным X и согласно Y" в одну
    атрибуцию, потому что между ними нет точки/запятой — только "и").
    """
    triggers = list(_ATTRIBUTION_TRIGGER_RE.finditer(text))
    results = []
    for i, m in enumerate(triggers):
        start = m.start()
        next_trigger_start = triggers[i + 1].start() if i + 1 < len(triggers) else len(text)
        end = min(start + max_len, next_trigger_start)
        snippet = re.split(r"[.;\n]", text[start:end])[0].strip()
        results.append(snippet)
    return results


def build_freshness_dates(
    *, full_text: str, generated_at: datetime, is_first_publish: bool = True
) -> "E.FreshnessDates":
    content_date_ref = E.DateRef(value=generated_at.astimezone(timezone.utc).date(), raw_text=None)
    semantic = find_semantic_date(full_text) or E.DateRef()

    return E.FreshnessDates(
        byline_date=content_date_ref,
        semantic_date=semantic,
        last_significant_update=content_date_ref,
        content_date=content_date_ref,
        footer_date=content_date_ref,
        new_h2_added_on_update=is_first_publish,
        author_schema_present=False,
        content_attributions=find_content_attributions(full_text),
    )
