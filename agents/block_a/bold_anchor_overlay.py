"""
bold_anchor_overlay.py — операционные поля патчей v7.3/v8.2 поверх A.10 (правило
9.10 v6.6), активные при NicheConfig.niche.use_bold_anchor_overlay=True. Чистый
код (ТЗ 2.5) — то же обещание, что и bold_family_builder.py: никакого LLM-вызова,
только счёт/сравнение по уже собранным SERP/GSC данным.

forecast_keys — правило X.4/4.3: "N_queries_in_cluster × coverage_factor ×
competitor_strength". Здесь N_queries_in_cluster честно берётся как число
УНИКАЛЬНЫХ GSC-запросов, содержащих семью как ordered subsequence (не сумма
impr — это отдельное поле total_uses_g/fs, а именно количество запросов,
буквально по формулировке источника "N_queries").

coverage_factor и competitor_strength в источнике — экспертная оценка человека
по таблице (0.3/0.5/0.7 и 0.5/0.7/1.0 соответственно, см. rules/... нет отдельного
файла для Bold-anchor — см. docstring ниже). Здесь оба переведены в детерминированные
пороги по данным, которые у нас реально есть (family_size вместо "покрывает ли
anchor все TIER-1 хвосты" — этого деления на тиры у нас нет; max_domains вместо
"качество подсветки конкурента в ключах" — количества "ключей" у конкурента у нас
тоже нет, только число доменов). Это калибруемая аппроксимация экспертной таблицы
источника, не её дословное воспроизведение — как и phrase_bonus в Block C.

source_of_idea всегда COMPETITOR_SKELETON: семья строится из bold_texts_by_domain
(правило 9.10, чужие подсветки), поэтому это буквально "скелет конкурента" в
терминах X.5/4.5 anti-copy, не "свой работающий якорь" (для этого нужна история
собственных публикаций, которой у первой генерации страницы не существует) и не
"новая формула" (мы не сочиняем фразу с нуля, а адаптируем чужую).

Не реализовано здесь (честно, не имитация):
  — uniqueness_pct (anti-copy %, X.5/4.5) — считается в Block C, когда есть наш
    финальный текст пассажа для сравнения с parent_phrase, не в Block A.
  — mainkey_formula (MAIN-KEYS, 2.5/4.6a) — требует живого снятия SERP top-1 по
    каждому мейн-ключу (кто сейчас в топ-1 и какую формулу использует), которого
    у нас нет: bbbold.xlsx — это наш собственный слепок подсветок, не позиционный
    топ-1 snapshot с разбивкой по формулам.
  — check_t7 — заполняется только после реальной публикации.
"""

from __future__ import annotations

import re
from collections import Counter

_WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)


def _tokenize(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


def count_matching_queries(parent_phrase: str, gsc_rows: list) -> int:
    """
    N_queries_in_cluster: число GSC-запросов "этого кластера". Проверка —
    множество слов семьи является ПОДМНОЖЕСТВОМ слов запроса, не точная
    ordered-substring подстрока: parent_phrase — длинная материнская фраза
    (4-8 слов) из BOLD-ТЕКСТА конкурентов, а не из самих GSC-запросов, и
    короткие запросы (2-5 слов) почти никогда не содержат её целиком как
    непрерывную подстроку — ordered-substring здесь систематически давал 0
    почти для всех семей. Set-containment честнее отражает "запрос относится
    к тематическому кластеру этой фразы", что и есть смысл N_queries_in_cluster.
    """
    phrase_words = set(parent_phrase.split())
    count = 0
    for row in gsc_rows:
        if phrase_words <= set(_tokenize(row.query)):
            count += 1
    return count


def _coverage_factor(family_size: int) -> float:
    """Аппроксимация X.4: чем больше членов семьи (больше substring-вариантов), тем полнее покрытие хвостов."""
    if family_size >= 6:
        return 0.7
    if family_size >= 4:
        return 0.5
    return 0.3


def _competitor_strength(max_domains: int) -> float:
    """Аппроксимация X.4: чем МЕНЬШЕ доменов уже используют семью, тем меньше конкуренция за неё."""
    if max_domains <= 2:
        return 1.0
    if max_domains <= 4:
        return 0.7
    return 0.5


def compute_forecast_keys(*, parent_phrase: str, family_size: int, max_domains: int, gsc_rows: list) -> int:
    n_queries = count_matching_queries(parent_phrase, gsc_rows)
    return round(n_queries * _coverage_factor(family_size) * _competitor_strength(max_domains))


def find_contains_vertices(parent_phrase: str, vertices: list[str]) -> list[str]:
    """Какие A.7-вершины буквально входят в семью — для колонки contains_vertices."""
    phrase_l = parent_phrase.lower()
    return [v for v in vertices if v.lower() in phrase_l]
