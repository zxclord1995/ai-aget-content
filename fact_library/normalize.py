"""
normalize.py — RawFact (как вернул LLM) -> ExtractedFact (канонизирован). Чистый код.

Делает три вещи, все — счётно-детерминированные (ТЗ 2.5):
  1. канонизирует единицы ('Мб'/'мб'/'MB' -> 'МБ') и числовой формат ('7,0' -> '7.0',
     '10 000' -> '10000') — иначе один факт от двух конкурентов не сойдётся при
     подсчёте консенсуса в verify.py;
  2. резолвит predicate против library/<vertical>/taxonomy.yaml: известный ключ —
     как есть; неизвестный — slugify + is_new_predicate=True (в
     taxonomy_unmapped.yaml на ревью человеку, факт при этом не теряется);
  3. строит Fact.id = {entity_slug|_generic}/{category}/{predicate}.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from schemas import fact_library as FL

_UNIT_CANON: dict[str, str] = {
    "мб": "МБ", "mb": "МБ", "мбайт": "МБ", "mbyte": "МБ", "мегабайт": "МБ",
    "гб": "ГБ", "gb": "ГБ", "гбайт": "ГБ", "гигабайт": "ГБ",
    "кб": "КБ", "kb": "КБ",
    "руб": "₽", "руб.": "₽", "рублей": "₽", "рубля": "₽", "р.": "₽", "₽": "₽", "rub": "₽",
    "день": "дней", "дня": "дней", "дней": "дней", "дн": "дней", "дн.": "дней", "суток": "дней", "сутки": "дней",
    "час": "часов", "часа": "часов", "часов": "часов", "ч": "часов", "ч.": "часов",
    "минут": "минут", "минута": "минут", "минуты": "минут", "мин": "минут", "мин.": "минут",
    "звезда": "звёзд", "звезды": "звёзд", "звёзд": "звёзд", "звезд": "звёзд", "★": "звёзд",
    "%": "%", "процент": "%", "процентов": "%",
    "гвоздь": "гб",  # (защита от мусора не нужна, оставлено пусто)
}
_UNIT_CANON.pop("гвоздь", None)

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_DIGIT_GROUP_RE = re.compile(r"^\d[\d   .,]*\d$|^\d$")

# BACKLOG.md fact_library п.4: бинарные предикаты (cashout/sbp_support/...) у
# экстрактора приходят то как "да", то как "поддерживается"/"есть" — один и тот
# же факт от разных источников выглядит по-разному в facts.xlsx и не совпадает
# как один и тот же ответ при сверке. Словарь общий с verify.py (там же был
# определён исторически) — используется и здесь для канонизации value, и в
# verify._consensus_key для консенсус-ключа, чтобы не разъезжались.
_WS_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[^\w\s./+-]", re.UNICODE)
YES_WORDS = {"да", "есть", "поддерживается", "доступно", "имеется", "yes", "true", "+"}
NO_WORDS = {"нет", "отсутствует", "не поддерживается", "недоступно", "no", "false", "-"}

# BACKLOG.md fact_library п.4: value — атомарное значение ("38", "да", "Кюрасао"),
# не обрывок предложения ("Приложение доступно для скачивания непосредственно…").
# rules/fact_extractor_rules.md уже просит модель класть короткую форму сюда —
# порог ниже ловит случаи, когда модель всё равно положила фразу.
#
# 5, не 3 (как черновой набросок в BACKLOG.md) — на реальном прогоне
# (legalbet.ru/Winline, 2026-09-29) порог 3 резал легитимные короткие
# атомарные значения длиной в 4 слова: "ООО «Управляющая компания НКС»"
# (legal_entity), "Москва, Пресненская наб., 8" (legal_address) — это не
# обрывки предложений, а нормальные факты, которые просто длиннее 3 слов.
# 5 всё ещё ловит реальный случай из этого пункта беклога ("Приложение
# доступно для скачивания непосредственно с сайта" — 7 слов).
VALUE_MAX_WORDS = 5

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def translit(text: str) -> str:
    return "".join(_TRANSLIT.get(ch, ch) for ch in text.lower())


def slugify(text: str) -> str:
    s = _SLUG_RE.sub("_", translit(text).strip().lower()).strip("_")
    return s or "unknown"


def entity_slug(entity: str | None) -> str:
    return slugify(entity) if entity else "_generic"


def canon_unit(unit: str | None) -> str | None:
    if not unit:
        return None
    key = unit.strip().lower()
    return _UNIT_CANON.get(key, unit.strip())


def canon_bool(text: str) -> str | None:
    """Точная да/нет-формулировка ('поддерживается', 'есть', 'нет'...) -> 'да'/'нет'.
    Не совпало (описательная фраза, число, что угодно другое) -> None, не бинарный факт."""
    raw = _PUNCT_RE.sub(" ", text.strip().lower())
    raw = _WS_RE.sub(" ", raw).strip()
    if raw in YES_WORDS:
        return "да"
    if raw in NO_WORDS:
        return "нет"
    return None


def _shorten_long_value(value: str) -> tuple[str, str | None]:
    """value длиннее VALUE_MAX_WORDS слов — экстрактор положил фразу вместо
    атомарного значения (BACKLOG.md fact_library п.4). Возвращает (обрезанное
    значение, исходная фраза) — исходная фраза непустая только если обрезали."""
    words = value.split()
    if len(words) <= VALUE_MAX_WORDS:
        return value, None
    return " ".join(words[:VALUE_MAX_WORDS]) + "…", value


def canon_number(value: str) -> str:
    """'7,0' -> '7.0'; '10 000' -> '10000'; нечисловое возвращает как есть (trim)."""
    v = value.strip()
    if _DIGIT_GROUP_RE.match(v):
        v = v.replace(" ", "").replace(" ", "").replace(" ", "")
        if v.count(",") == 1 and "." not in v:
            v = v.replace(",", ".")
        else:
            v = v.replace(",", "")
        return v
    return v


def resolve_predicate(*, category: str, raw_key: str, taxonomy: dict) -> tuple[str, str, bool]:
    """
    (итоговая category, итоговый predicate slug, is_new).

    Известный ключ в переданной категории -> как есть. Если ключа там нет, но он
    есть в ДРУГОЙ категории таксономии (LLM ошибся категорией, напр. cupis_type
    под OTHER вместо LICENSE) -> берём каноническую пару (category, predicate).
    Иначе -> slug + is_new=True.
    """
    cats = taxonomy.get("categories") or {}
    slug = slugify(raw_key)

    def _match_in(cat: str) -> str | None:
        known = (cats.get(cat, {}) or {}).get("predicates") or {}
        if slug in known:
            return slug
        for k in known:
            if slugify(k) == slug:
                return k
        return None

    hit = _match_in(category)
    if hit is not None:
        return category, hit, False
    for other_cat in cats:
        if other_cat == category:
            continue
        hit = _match_in(other_cat)
        if hit is not None:
            return other_cat, hit, False
    return category, slug, True


def valid_categories(taxonomy: dict) -> set[str]:
    return set((taxonomy.get("categories") or {}).keys())


def normalize_fact(
    *,
    raw: "FL.RawFact",
    vertical: str,
    entity: str | None,
    taxonomy: dict,
    source_doc: "FL.SourceDoc",
    warnings: list[str] | None = None,
) -> "FL.ExtractedFact":
    """warnings — если передан список, в него добавляется предупреждение при
    обрезке слишком длинного value (BACKLOG.md fact_library п.4); используется
    build.py для BuildReport.warnings. Необязателен — старые вызовы (тесты)
    продолжают работать без него."""
    category = raw.category if raw.category in valid_categories(taxonomy) else "OTHER"
    category, predicate, is_new = resolve_predicate(
        category=category, raw_key=raw.predicate_key, taxonomy=taxonomy
    )

    unit = canon_unit(raw.unit)
    value = canon_number(raw.value)
    value_text = (raw.value_text or "").strip() or None

    if not _DIGIT_GROUP_RE.match(value):
        as_bool = canon_bool(value)
        if as_bool is not None:
            # бинарный предикат — канон "да"/"нет" вместо "поддерживается"/"есть"/...,
            # иначе один и тот же факт от разных источников выглядит по-разному
            # в facts.xlsx (BACKLOG.md fact_library п.4).
            value = as_bool
        else:
            if value_text is None:
                # нечисловое короткое значение без явного value_text — оно и есть полное
                value_text = value
            value, original = _shorten_long_value(value)
            if original is not None and warnings is not None:
                warnings.append(
                    f"{predicate}: value длиннее {VALUE_MAX_WORDS} слов "
                    f'("{original}" -> "{value}"), полная фраза — в value_text'
                )

    return FL.ExtractedFact(
        category=category,
        predicate=predicate,
        predicate_label=raw.predicate_label.strip() or predicate,
        is_new_predicate=is_new,
        value=value,
        unit=unit,
        value_text=value_text,
        statement_ru=raw.statement_ru.strip(),
        source_doc=source_doc,
    )


def fact_id(*, entity: str | None, category: str, predicate: str) -> str:
    return f"{entity_slug(entity)}/{category}/{predicate}"
