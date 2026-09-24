"""
BM25-NF — bold-семьи из подсветок SERP (правило 9.10). Полностью алгоритмический
код — формулы Family Score ниже реализуют формулы правила буквально, без LLM.

Строит A.10: материнские фразы (4-8 слов), под которые стоит проектировать текст,
чтобы автоматически захватить максимум коротких substring-вхождений.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

_WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)

# Boilerplate-фильтр харвеста (SPEC-перестройка legalbet-text, Ф26): навигация,
# сайдбары, домены доноров и дат-метки, попавшие в bold-фрагменты вместе с
# реальным содержанием — эмпирика из SPEC (харвест "промокод BETBOOM" дал
# belgrade/dacha/sovsport/com/авг/июл как частые "термы"). Без фильтра такие
# слова искажают частоты и попадают в семьи как бессмысленные n-граммы. Список
# не исчерпывающий — тот же принцип пополнения по находкам, что у остальных
# словарей этого пайплайна (_RISK_COUNT_NOUNS в hallucination_audit.py и т.п.).
_BOILERPLATE_WORDS = frozenset({
    # частые русские сокращения месяцев, попадающие в bold как дат-метки, не тема
    "янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек",
    # общие TLD/технические токены доменов доноров
    "com", "ru", "net", "org", "www", "http", "https",
    # UI/навигационная лексика, часто подсвечиваемая как часть сниппета — "регистрация"
    # намеренно НЕ в списке: для ниши беттинга это содержательный термин ("фрибет за
    # регистрацию"), не UI-мусор, в отличие от общих "меню"/"подробнее"/"войти".
    "меню", "войти", "подробнее", "читать", "далее", "наверх", "назад",
})


def _tokenize(text: str) -> list[str]:
    return [w for w in _WORD_RE.findall(text.lower()) if w not in _BOILERPLATE_WORDS]


def _extract_ngrams(words: list[str], min_len: int = 4, max_len: int = 8) -> list[str]:
    ngrams = []
    for n in range(min_len, min(max_len, len(words)) + 1):
        for i in range(len(words) - n + 1):
            ngrams.append(" ".join(words[i : i + n]))
    return ngrams


def _query_impr_for_ngram(ngram: str, gsc_rows: list) -> int:
    """impr(T) правила 9.10: суммарные показы GSC-запросов, где T — substring слов запроса."""
    ngram_words = ngram.split()
    n = len(ngram_words)
    total = 0
    for row in gsc_rows:
        q_words = _tokenize(row.query)
        for i in range(len(q_words) - n + 1):
            if q_words[i : i + n] == ngram_words:
                total += row.impressions
                break
    return total


@dataclass
class BoldFamily:
    parent_phrase: str
    family_size: int
    max_domains: int
    total_uses: int  # суммарный count по подсветкам (google+yandex не различаем без разметки)
    fs: float
    fs_adjusted: float
    overlap_rank: int
    contains_vertices: list[str] = field(default_factory=list)
    # Харвест-паспорт (П1, 1.5 плана внедрения legalbet-skill): самый частый
    # source_class (agents/block_a/collector_serp.py::classify_source_class)
    # среди n-грамм-членов семьи — "unknown", если ни один входной элемент его
    # не нёс (старые 2-элементные вызовы без source_class, см. ниже).
    dominant_source_class: str = "unknown"


def build_bold_families(
    bold_texts_by_domain: list[tuple[str, str]] | list[tuple[str, str, str]],
    gsc_rows: list,
    *,
    min_ngram_len: int = 4,
    max_ngram_len: int = 8,
    min_domain_freq: int = 2,
    min_family_size: int = 3,
    min_max_domains: int = 3,
    alpha: float = 1.5,
) -> list[BoldFamily]:
    """
    Алгоритм построения семей (правило 9.10, полностью):
      1. n-граммы 4-8 слов из bold-текстов.
      2. Фильтр domain frequency >= 2 доменов.
      3-4. Parent mapping + транзитивный root.
      5. Группировка в семьи по root.
      6. Фильтр качества: >=3 членов семьи, >=1 член с >=3 доменов.
      7. FS по формуле contrib(child) = impr(child) * (1+depth)^(-alpha).
      8-9. Overlap groups (по общим членам) -> FS_adjusted = FS * 0.5^overlap_rank.

    bold_texts_by_domain — элементы `(domain, text)` ИЛИ `(domain, text,
    source_class)` (харвест-паспорт, П1/1.5); третий элемент опционален для
    обратной совместимости со старыми вызовами/тестами — отсутствующий
    source_class учитывается как "unknown" в dominant_source_class семьи, не
    ломает счёт остального алгоритма (family/FS-математика ту же).
    """
    # Шаг 1: n-граммы по доменам
    ngram_domains: dict[str, set[str]] = defaultdict(set)
    ngram_uses: dict[str, int] = defaultdict(int)
    ngram_source_classes: dict[str, Counter] = defaultdict(Counter)
    for entry in bold_texts_by_domain:
        domain, text, *rest = entry
        source_class = rest[0] if rest else "unknown"
        words = _tokenize(text)
        for ngram in _extract_ngrams(words, min_ngram_len, max_ngram_len):
            ngram_domains[ngram].add(domain)
            ngram_uses[ngram] += 1
            ngram_source_classes[ngram][source_class] += 1

    # Шаг 2: фильтр domain frequency
    candidates = {ng for ng, doms in ngram_domains.items() if len(doms) >= min_domain_freq}
    if not candidates:
        return []

    # Шаг 3: parent mapping — самая длинная кандидат-фраза, содержащая ng как substring
    candidates_by_len = sorted(candidates, key=lambda ng: len(ng.split()), reverse=True)

    def find_parent(ng: str) -> str:
        ng_words = ng.split()
        best: str | None = None
        for other in candidates_by_len:
            if other == ng:
                continue
            other_words = other.split()
            if len(other_words) <= len(ng_words):
                continue
            joined = " " + " ".join(other_words) + " "
            if f" {' '.join(ng_words)} " in joined:
                if best is None:
                    best = other
                else:
                    best_words = best.split()
                    if len(other_words) > len(best_words) or (
                        len(other_words) == len(best_words) and ngram_uses[other] > ngram_uses[best]
                    ):
                        best = other
        return best if best is not None else ng

    parent_map = {ng: find_parent(ng) for ng in candidates}

    def resolve_root(ng: str, _seen: set[str] | None = None) -> str:
        _seen = _seen or set()
        if ng in _seen:
            return ng  # защита от цикла
        parent = parent_map.get(ng, ng)
        if parent == ng:
            return ng
        return resolve_root(parent, _seen | {ng})

    # Шаг 4-5: группировка по root
    families_members: dict[str, set[str]] = defaultdict(set)
    for ng in candidates:
        root = resolve_root(ng)
        families_members[root].add(ng)
        families_members[root].add(root)

    # Шаг 6: фильтр качества
    qualified: dict[str, set[str]] = {}
    for root, members in families_members.items():
        max_domains = max(len(ngram_domains[m]) for m in members)
        if len(members) >= min_family_size and max_domains >= min_max_domains:
            qualified[root] = members

    if not qualified:
        return []

    # Шаг 7: Family Score
    def family_fs(root: str, members: set[str]) -> float:
        root_len = len(root.split())
        total = 0.0
        for m in members:
            impr = _query_impr_for_ngram(m, gsc_rows)
            depth = root_len - len(m.split())
            total += impr * (1 + depth) ** (-alpha)
        return total

    fs_by_root = {root: family_fs(root, members) for root, members in qualified.items()}

    # Шаг 8: overlap groups по общим членам (union по пересечению)
    roots = list(qualified.keys())
    overlap_group_id: dict[str, int] = {}
    next_group = 0
    for i, root in enumerate(roots):
        if root in overlap_group_id:
            continue
        overlap_group_id[root] = next_group
        for other in roots[i + 1 :]:
            if other in overlap_group_id:
                continue
            if qualified[root] & qualified[other]:
                overlap_group_id[other] = next_group
        next_group += 1

    groups: dict[int, list[str]] = defaultdict(list)
    for root, gid in overlap_group_id.items():
        groups[gid].append(root)

    overlap_rank: dict[str, int] = {}
    for gid, members in groups.items():
        ranked = sorted(members, key=lambda r: fs_by_root[r], reverse=True)
        for rank, root in enumerate(ranked):
            overlap_rank[root] = rank

    # Шаг 9: собрать результат
    results: list[BoldFamily] = []
    for root, members in qualified.items():
        fs = fs_by_root[root]
        rank = overlap_rank[root]
        fs_adjusted = fs * (0.5**rank)
        max_domains = max(len(ngram_domains[m]) for m in members)
        total_uses = sum(ngram_uses[m] for m in members)
        family_source_counter: Counter = Counter()
        for m in members:
            family_source_counter.update(ngram_source_classes[m])
        dominant_source_class = (
            family_source_counter.most_common(1)[0][0] if family_source_counter else "unknown"
        )
        results.append(
            BoldFamily(
                parent_phrase=root,
                family_size=len(members),
                max_domains=max_domains,
                total_uses=total_uses,
                fs=round(fs, 2),
                fs_adjusted=round(fs_adjusted, 2),
                overlap_rank=rank,
                dominant_source_class=dominant_source_class,
            )
        )

    results.sort(key=lambda f: f.fs_adjusted, reverse=True)
    return results
