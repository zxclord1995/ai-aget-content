"""
geo_checklist.py — код-проверки Части 8 (Geo-overlay), активные только при
NicheMeta.is_geo_page=True. Каждая функция реализует ОДНО правило 8.3.x буквально
countable-способом (ТЗ 2.5) — подстрока/regex/счёт, не вопрос к модели.

Честно НЕ реализовано здесь (не имитация, см. подробности в docstring каждой
функции, где применимо):
  8.3.4 (обязательные/запрещённые блоки по sensitivity) — реализована только
    антипаттерн-часть (запрещённые формулировки для High); "обязательные блоки
    присутствуют" требует понимания СМЫСЛА H2 (адрес/часы работы/маршрут), не
    только текстового совпадения — оставлено как чек-лист-заметка, не авто-проверка.
  8.3.9 (disambiguation) — эвристика вместо полноценной проверки: ищет топоним +
    один из типовых уточняющих слов рядом, не понимает семантику "первое
    упоминание в тексте" точно.
  8.3.11 (Global vs Local target) — стратегическое решение по live-SERP snapshot,
    не текстовая проверка. Не реализовано.
  Топоним только в склонённой форме (антипаттерн, 8.5) — требует морфоанализатора
    (тот же пробел, что у vertex_audit.py OK_PRIMARY_MORPH). Не реализовано.
  8.3.8 LSQ coverage реализована по ТОМУ ЖЕ принципу, что gap_checklist.py —
    каждый LSQ из GeoFrame.locally_significant_queries должен иметь H2/FAQ дом.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

_WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)
_DISAMBIGUATION_QUALIFIERS = ("город", "область", "район", "регион", "штат", "провинция", "деревня", "посёлок")
_FORBIDDEN_HIGH_SENSITIVITY_PHRASES = ("по всей стране", "онлайн обслуживание", "работаем дистанционно")


def _tokenize(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


def _first_n_words(text: str, n: int) -> str:
    words = text.split()
    return " ".join(words[:n])


def check_geo_anchor_in_title_h1(*, title: str, h1: str, primary_toponym: str) -> bool:
    """8.3.1: главная локация буквально в Title И H1."""
    toponym_l = primary_toponym.lower()
    return toponym_l in title.lower() and toponym_l in h1.lower()


def check_geo_hierarchy_in_first_200_words(*, full_text: str, geo_hierarchy: list[str]) -> bool:
    """8.3.2: в первых 200 словах — иерархия локации, >=3 уровня (городская) / >=2 (региональная)."""
    if not geo_hierarchy:
        return False
    window = _first_n_words(full_text, 200).lower()
    found = sum(1 for level in geo_hierarchy if level.lower() in window)
    min_levels = 3 if len(geo_hierarchy) >= 3 else 2
    return found >= min_levels


def check_geocoded_address(*, full_text: str, postal_code: str | None) -> bool:
    """8.3.3: почтовый индекс ИЛИ паттерн 'улица ... дом ... город' в тексте."""
    if postal_code and postal_code in full_text:
        return True
    return bool(re.search(r"улиц[а-я]*[^.]{0,40}дом[^.]{0,40}", full_text, re.IGNORECASE))


def check_neighbor_geo_coverage(*, full_text: str, neighbor_locations: list[str], min_required: int = 3) -> bool:
    """8.3.5: >=3 соседних локации упомянуты (>=2 для региональной — вызывающий код передаёт min_required)."""
    text_l = full_text.lower()
    found = sum(1 for n in neighbor_locations if n.lower() in text_l)
    return found >= min_required


def check_local_salient_terms(*, full_text: str, local_landmarks: list[str], min_required: int = 3) -> bool:
    """8.3.6: в первых 200 словах >=3 локальных сущностей (ориентир/админ/регулятор/транспорт)."""
    window = _first_n_words(full_text, 200).lower()
    found = sum(1 for term in local_landmarks if term.lower() in window)
    return found >= min_required


def check_grammatical_geo_connection(*, full_text: str, main_entity: str, geo_scope: str, min_required: int = 3) -> bool:
    """8.3.7: '{сущность} ... в ... {локация}' — явная связь, >=3 раза в разных местах документа."""
    primary_toponym = geo_scope.split(",")[0].strip()
    pattern = re.compile(
        rf"{re.escape(main_entity)}[\s\w]{{0,30}}\bв\b[\s]+{re.escape(primary_toponym)}", re.IGNORECASE
    )
    return len(pattern.findall(full_text)) >= min_required


def check_lsq_coverage(
    *, locally_significant_queries: list[str], skeleton_headings: list[str], faq_questions: list[str]
) -> list[str]:
    """
    8.3.8: каждый LSQ должен иметь H2/FAQ дом — тот же принцип, что gap_checklist.py.
    LSQ считается закрытым, если ВСЕ его слова встречаются в каком-то одном H2/FAQ
    (не обязательно как точная фраза — мягче буквального substring). Возвращает
    список непокрытых LSQ.
    """
    coverage_targets = [set(_tokenize(t)) for t in [*skeleton_headings, *faq_questions]]
    uncovered = []
    for lsq in locally_significant_queries:
        lsq_words = set(_tokenize(lsq))
        if not any(lsq_words <= target_words for target_words in coverage_targets):
            uncovered.append(lsq)
    return uncovered


def check_disambiguation_present(*, full_text: str, primary_toponym: str) -> bool:
    """8.3.9 (эвристика): рядом с первым упоминанием топонима — уточняющее слово типа 'город'/'область'."""
    idx = full_text.lower().find(primary_toponym.lower())
    if idx == -1:
        return False
    window = full_text[max(0, idx - 30) : idx + len(primary_toponym) + 30].lower()
    return any(q in window for q in _DISAMBIGUATION_QUALIFIERS)


def check_mention_channels(
    *, primary_toponym: str, title: str, meta_description: str, h1: str, content_headings: list[str], content_text: str
) -> int:
    """8.3.10: число каналов (из TITLE/META/H1/H2/CONTENT), где встречается топоним. Норма >=4."""
    toponym_l = primary_toponym.lower()
    channels = 0
    if toponym_l in title.lower():
        channels += 1
    if toponym_l in meta_description.lower():
        channels += 1
    if toponym_l in h1.lower():
        channels += 1
    if any(toponym_l in h.lower() for h in content_headings):
        channels += 1
    if toponym_l in content_text.lower():
        channels += 1
    return channels


def check_no_forbidden_high_sensitivity_phrases(*, full_text: str) -> list[str]:
    """8.3.4 антипаттерн-часть: High sensitivity — эти формулировки понижают local intent."""
    text_l = full_text.lower()
    return [p for p in _FORBIDDEN_HIGH_SENSITIVITY_PHRASES if p in text_l]


def check_currency_format_consistent(*, full_text: str) -> bool:
    """8.3.12: одна валюта — не смешивать ₽/$/€ на одной РФ-странице."""
    symbols_present = {s for s in ("₽", "$", "€") if s in full_text}
    return len(symbols_present) <= 1


def check_no_8800_as_primary(*, full_text: str, phone_city_code: str | None) -> bool:
    """8.3.12: для локальной high-sensitivity страницы код города должен встречаться, 8800 — не единственный."""
    has_8800 = bool(re.search(r"8[\s-]?800", full_text))
    has_city_code = bool(phone_city_code) and phone_city_code in full_text
    return not has_8800 or has_city_code


def check_no_city_list_spam(*, full_text: str, min_cities_in_a_row: int = 4) -> bool:
    """
    8.5 антипаттерн: N+ топонимов через запятую в одном месте — gateway-spam.
    Эвристика: N капитализированных слов подряд, разделённых только запятыми/пробелами.
    """
    pattern = re.compile(r"(?:[А-ЯЁ][а-яё]+,\s*){" + str(min_cities_in_a_row - 1) + r",}[А-ЯЁ][а-яё]+")
    return pattern.search(full_text) is None
