"""
Извлечение цитатных групп — топ-15 биграмм и топ-15 триграмм из GSC-хвостов,
ранжированных по суммарному impr (правило 2.2c). Полностью алгоритмический —
n-граммы + агрегация, счётная операция (ТЗ 2.5), LLM не участвует.

Раньше a3_citation_groups оставалась available=False насовсем: правило 2.2c не
попало в rules/block_a_rules.md при первичном разложении мастер-промпта по
блокам, хотя нужные данные (GscQueryRow) — тот же collector_gsc.py, что уже
используется для a1_gsc_axes/a7_vertices. Пропуск был не нейтральным:
agents/block_c/pipeline.py._citation_rows_from_block_a() и
agents/block_e/citation_groups.py оба читают эту секцию — при available=False
получали [] и правило 4.1f ("все 15+15 биграмм/триграмм закрыты буквальными
вхождениями") в гейте E->publish проходило не потому что проверено, а потому
что проверять было нечего (пустой список тривиально "весь закрыт").

"Хвосты" = все GSC-запросы, кроме core_vertex_query — тот же принцип
исключения, что у tail_queries в pipeline.py для a1_gsc_axes: 2.2c формулирует
правило про хвостовые запросы, не про сам целевой запрос.

Фильтр служебных слов на границах n-граммы (добавлено 2026-09-16, реальный
прогон): чистое скользящее окно по токенам запроса даёт не только связные
словосочетания, но и обрывки типа "на спорт в", "на спорт букмекерские" —
предлог/союз на границе означает, что n-грамма — середина более длинной фразы,
не самостоятельный цитируемый оборот. Правило 4.1f требует буквального
вхождения КАЖДОЙ такой строки в текст — вписать грамматически рваный обрывок
естественно невозможно, только искусственным кейворд-стаффингом (найдено по
прямому замечанию оператора на реальном прогоне). n-граммы, начинающиеся или
заканчивающиеся предлогом/союзом/частицей, отбрасываются ДО ранжирования по
impr — не после: обрывок с высоким impr не должен вытеснять из топ-15 связное
словосочетание с более низким impr только потому, что чаще встречается как
фрагмент разных запросов.
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from collector_gsc import GscQueryRow  # noqa: E402

_WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)

# Предлоги/союзы/частицы — n-грамма, начинающаяся или заканчивающаяся одним из
# этих слов, почти всегда обрывок более длинного запроса ("на спорт в", "и все
# букмекерские"), не самостоятельное словосочетание, которое можно естественно
# процитировать в тексте. Не претендует на лингвистическую полноту — список
# закрывает частотный случай, не общий грамматический разбор (ТЗ 2.5: n-граммы
# — счётная операция, не задача для LLM).
_BOUNDARY_STOPWORDS = frozenset({
    "в", "во", "на", "с", "со", "к", "ко", "у", "о", "об", "обо", "от", "ото",
    "до", "из", "изо", "по", "за", "для", "и", "или", "а", "но", "что", "как",
    "не", "ли", "же", "то", "это", "при", "под", "подо", "над", "надо", "без",
    "безо", "про", "через", "чтобы", "да", "ни", "бы",
})


def _has_weak_boundary(ngram: str) -> bool:
    tokens = ngram.split(" ")
    return tokens[0] in _BOUNDARY_STOPWORDS or tokens[-1] in _BOUNDARY_STOPWORDS


def _tokenize(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


@dataclass(frozen=True)
class CitationGroupCandidate:
    phrase: str
    n_words: int
    impr_sum: int


def _ngrams(words: list[str], n: int) -> list[str]:
    return [" ".join(words[i : i + n]) for i in range(len(words) - n + 1)]


def build_citation_groups(
    rows: list[GscQueryRow],
    *,
    core_vertex_query: str | None = None,
    top_n: int = 15,
) -> tuple[list[CitationGroupCandidate], list[CitationGroupCandidate]]:
    """
    Правило 2.2c: топ-15 биграмм + топ-15 триграмм из GSC-хвостов по impr-весу.
    core_vertex_query исключается из хвостов (тот же принцип, что tail_queries
    для a1_gsc_axes в pipeline.py) — правило про хвостовые запросы, не про сам
    целевой запрос.
    """
    bigram_impr: dict[str, int] = defaultdict(int)
    trigram_impr: dict[str, int] = defaultdict(int)

    for row in rows:
        if core_vertex_query is not None and row.query == core_vertex_query:
            continue
        words = _tokenize(row.query)
        for bg in _ngrams(words, 2):
            if not _has_weak_boundary(bg):
                bigram_impr[bg] += row.impressions
        for tg in _ngrams(words, 3):
            if not _has_weak_boundary(tg):
                trigram_impr[tg] += row.impressions

    top_bigrams = [
        CitationGroupCandidate(phrase=phrase, n_words=2, impr_sum=impr)
        for phrase, impr in sorted(bigram_impr.items(), key=lambda kv: kv[1], reverse=True)[:top_n]
    ]
    top_trigrams = [
        CitationGroupCandidate(phrase=phrase, n_words=3, impr_sum=impr)
        for phrase, impr in sorted(trigram_impr.items(), key=lambda kv: kv[1], reverse=True)[:top_n]
    ]
    return top_bigrams, top_trigrams
