"""
hallucination_audit.py — код-валидатор Verified_Source (правило 3.11), НЕ агент.

Источник факта — сравнение с Product Fact Sheet (block_a.a5_pfs), это буквально
"проверка, сводимая к сравнению" (ТЗ 2.5) — код, не вопрос к модели. Модель,
которая сгенерировала триплет, не должна сама себе выставлять Verified_Source —
иначе она может "подтвердить" собственную галлюцинацию.

Два осознанных сужения буквального правила 3.11, оба задокументированы, а не
скрыты:

1. SERP-3+/SERP-1-2 (доработано на Этапе 6, после первой версии этого файла).
   collector_competitors.py теперь хранит body_text (полный видимый текст
   сохранённой страницы конкурента, не только заголовки H1-H4) — competitor_body_texts
   передаётся сюда из pipeline.py. Если факт не найден в PFS: считаем, в скольких
   ТЕЛАХ страниц конкурентов буквально встречается заявленное значение (Object,
   либо Subject для именованных DEFINITION) — >=3 совпадения -> SERP-3+ (0.9),
   1-2 -> SERP-1-2 (0.7), 0 -> UNVERIFIED. Остаточное упрощение: поиск буквальный
   (case-insensitive substring), body_text — сырой текст всей страницы без
   readability-экстракции (может содержать текст меню/футера конкурента, не
   только контент статьи) — это может изредка завышать совпадение на случайных
   фразах в навигации, но не занижает (не может скрыть реальный источник).

2. Не каждый триплет — проверяемое фактическое утверждение. Правило 3.11 само
   перечисляет узкий круг типов ("Что проверяется": TEMPORAL/QUANTITATIVE-факты,
   именованные DEFINITION-продукты, AUTHORSHIP_TRUST) — не весь триплет-граф.
   Триплеты вне этого круга (общее PROPERTY/MECHANICS-описание механики продукта
   без чисел и без имени бренда) не являются внешне проверяемым фактом-утверждением
   и помечаются OWN ("наше описательное утверждение"), а не UNVERIFIED — иначе
   гейт D->E был бы непроходим для ЛЮБОЙ страницы (unverified_triplets проверяет
   ВСЕ триплеты без фильтра по типу, см. schemas/block_d.schema.py). Это прагматичное,
   явно задокументированное решение, не тихая подмена буквы правила.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_d as D
from schemas.common import VerifiedSource

TripletType = D.TripletType

import re

_DIGIT_RE = re.compile(r"\d")


def _has_number_or_date(text: str) -> bool:
    return bool(_DIGIT_RE.search(text))


def _looks_like_named_product(subject: str) -> bool:
    """Эвристика "именованный продукт/акция": заглавная буква не в первом слове."""
    words = subject.split()
    return len(words) > 1 and any(w[0].isupper() for w in words[1:] if w)


def needs_hallucination_check(triplet_type: "TripletType", subject: str, object_: str) -> bool:
    """Правило 3.11, раздел 'Что проверяется': TEMPORAL/QUANTITATIVE (число в Object),
    именованный DEFINITION, TRUST (ближайший аналог AUTHORSHIP_TRUST в нашем 8-типном
    enum, см. rules/block_d_rules.md)."""
    if _has_number_or_date(object_):
        return True
    if triplet_type == TripletType.DEFINITION and _looks_like_named_product(subject):
        return True
    if triplet_type == TripletType.TRUST:
        return True
    return False


def matches_pfs(subject: str, object_: str, pfs_rows: list[dict]) -> bool:
    """
    Буквальное совпадение (case-insensitive substring) с VALUE из A.5 PFS.

    Намеренно НЕ сверяет с parameter (категорией/заголовком строки PFS): триплет
    "программа лояльности Афина" и PFS-строка parameter="Программа лояльности"
    имели бы совпадение по категории, даже когда конкретное имя ("Афина") —
    галлюцинация, а не то, что реально числится в PFS ("VIP-кэшбэк"). Проверяться
    должно именно заявленное значение/имя, а не тема строки.
    """
    subject_l, object_l = subject.lower(), object_.lower()
    for row in pfs_rows:
        if not isinstance(row, dict):
            continue
        value = str(row.get("value", "")).lower()
        if value and (value in object_l or value in subject_l):
            return True
    return False


def count_competitor_mentions(claim_text: str, competitor_body_texts: list[str]) -> int:
    """В скольких ИЗ переданных body_text буквально (case-insensitive) встречается claim_text."""
    claim_l = claim_text.lower().strip()
    if not claim_l:
        return 0
    return sum(1 for body in competitor_body_texts if body and claim_l in body.lower())


def compute_verified_source(
    *,
    subject: str,
    object_: str,
    triplet_type: "TripletType",
    pfs_rows: list[dict],
    competitor_body_texts: list[str] | None = None,
) -> "VerifiedSource":
    if not needs_hallucination_check(triplet_type, subject, object_):
        return VerifiedSource.OWN
    if matches_pfs(subject, object_, pfs_rows):
        return VerifiedSource.OSL

    claim_text = object_ if _has_number_or_date(object_) else subject
    mentions = count_competitor_mentions(claim_text, competitor_body_texts or [])
    if mentions >= 3:
        return VerifiedSource.SERP_3_PLUS
    if mentions >= 1:
        return VerifiedSource.SERP_1_2
    return VerifiedSource.UNVERIFIED
