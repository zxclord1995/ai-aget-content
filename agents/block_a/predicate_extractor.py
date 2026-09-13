"""
Извлечение canonical predicate-групп вокруг вершин (правило 9.9). Алгоритмический
код — словарь корней + окно ±10 слов + детектор тире-связки — не LLM (ТЗ 2.5).

Ограничение: сопоставление предикатов идёт по корням слов (substring), не полным
морфологическим разбором — эмпирические корни взяты буквально из примеров правила
9.9 в мастер-промпте. Это эвристика первого прохода; для продакшена стоит заменить
на pymorphy2/UD-парсер, но для Этапа 3 (без агентов вне classifier_agent.py) этого
достаточно, чтобы построить A.9 без LLM-вызова на каждую вершину.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass

# 13 канонических групп -> корни слов (буквально из эмпирики правила 9.9).
# Строки соответствуют значениям PredicateGroup в schemas/block_a.schema.py —
# сравнение по строке, не по импорту enum (см. docstring pipeline.py про
# невозможность обычного `import` dotted-файлов вне schemas/__init__.py).
PREDICATE_ROOTS: dict[str, list[str]] = {
    "INPUT_PROCESS": ["регистрац", "актив", "ввод", "вводит", "указыва"],
    "WORK_FUNCTION": ["действ", "работа", "примен", "актуальн"],
    "IS_DEFINITION": ["явля", "представля"],  # "это" и тире — отдельная проверка
    "OBTAIN": ["получ", "забра", "верну"],
    "AUDIENCE_TARGET": ["для новых", "доступн", "предназнач"],
    "GIVE_VALUE": ["дает", "даёт", "дают", "выда", "начисл", "принос"],
    "POSSIBILITY": ["мож", "возможн", "позвол"],
    "TIME_VALIDITY": ["истек", "продл", "обновл", "провер"],
    "PUBLISH_SOURCE": ["публику", "размеща", "доступен на", "доступна на"],
    "EXISTENCE": ["есть", "существ", "имеет", "содерж"],
    "REQUIRE_CONDITION": ["требу", "нужн", "необходим"],
    "ALTERNATIVE_RESULT": ["отлича", "превосход", "превыша"],
    "EXPIRE": ["сгора", "прекраща", "обнуля"],
}

_SENTENCE_SPLIT_RE = re.compile(r"[.!?\n]+")
_WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT_RE.split(text) if s.strip()]


@dataclass(frozen=True)
class PredicateMatch:
    predicate_root: str
    group: str
    object_text: str
    domain: str | None


def _tokenize(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


def _find_vertex_span(words: list[str], vertex_words: list[str]) -> tuple[int, int] | None:
    """Строгое вхождение (gap=0) — ordered substring, как того требует правило 9.9 шаг 1."""
    n = len(vertex_words)
    for i in range(len(words) - n + 1):
        if words[i : i + n] == vertex_words:
            return i, i + n
    return None


def _detect_tire_svyazka(sentence: str, vertex: str) -> bool:
    """Правило 9.9, находка 1: тире сразу после вершины — сильный IS_DEFINITION."""
    idx = sentence.lower().find(vertex.lower())
    if idx == -1:
        return False
    tail = sentence[idx + len(vertex) :].lstrip()
    return tail.startswith("—") or tail.startswith("- ") or tail.startswith("-")


def _extract_object(words: list[str], predicate_idx: int, max_len: int = 6) -> str:
    stop_words = {"и", "в", "на", "с", "к", "у", "а", "но"}
    obj_words = words[predicate_idx + 1 : predicate_idx + 1 + max_len]
    while obj_words and obj_words[0] in stop_words:
        obj_words = obj_words[1:]
    return " ".join(obj_words)


def find_predicate_matches_in_sentence(sentence: str, vertex: str) -> list[PredicateMatch]:
    """
    Правило 9.9 полностью на одном предложении: строгое вхождение вершины,
    окно ±10 слов (5 до, 10 после — для passive voice), детектор тире-связки,
    "это" как IS_DEFINITION на равных с "являет/представ".
    """
    words = _tokenize(sentence)
    vertex_words = _tokenize(vertex)
    span = _find_vertex_span(words, vertex_words)
    if span is None:
        return []
    start, end = span

    matches: list[PredicateMatch] = []

    if _detect_tire_svyazka(sentence, vertex):
        matches.append(PredicateMatch(predicate_root="—", group="IS_DEFINITION", object_text=_extract_object(words, end - 1), domain=None))

    window_start = max(0, start - 5)
    window_end = min(len(words), end + 10)
    for i in range(window_start, window_end):
        if start <= i < end:
            continue  # сам текст вершины не считаем предикатом
        word = words[i]
        if word == "это":
            matches.append(PredicateMatch(predicate_root="это", group="IS_DEFINITION", object_text=_extract_object(words, i), domain=None))
            continue
        for group, roots in PREDICATE_ROOTS.items():
            if any(root in word for root in roots):
                matches.append(PredicateMatch(predicate_root=word, group=group, object_text=_extract_object(words, i), domain=None))
                break

    return matches


@dataclass
class VertexPredicateStats:
    vertex: str
    competitor_tf: int
    top_predicates: list[tuple[str, int]]
    top_predicate_groups: list[tuple[str, int]]
    top_objects: list[str]
    gap_predicate_groups: list[str]
    overlap_penalty_predicates: list[str]


def build_vertex_predicate_stats(
    vertex: str, sentences_by_domain: dict[str, list[str]], *, overlap_domain_ratio: float = 0.6
) -> VertexPredicateStats:
    """
    Строит A.9-статистику для одной вершины по корпусу предложений, сгруппированному
    по домену (обычно — предложения из полных SERP-сниппетов топ-10 конкурентов).
    """
    predicate_counts: Counter[str] = Counter()
    group_counts: Counter[str] = Counter()
    object_counts: Counter[str] = Counter()
    domains_with_triplet: set[str] = set()
    predicate_domains: dict[str, set[str]] = defaultdict(set)

    for domain, sentences in sentences_by_domain.items():
        for sentence in sentences:
            matches = find_predicate_matches_in_sentence(sentence, vertex)
            if matches:
                domains_with_triplet.add(domain)
            for m in matches:
                predicate_counts[m.predicate_root] += 1
                group_counts[m.group] += 1
                if m.object_text:
                    object_counts[m.object_text] += 1
                predicate_domains[m.predicate_root].add(domain)

    n_domains = max(len(sentences_by_domain), 1)
    overlap_penalty = [
        pred for pred, doms in predicate_domains.items() if len(doms) / n_domains >= overlap_domain_ratio
    ]

    all_groups = set(PREDICATE_ROOTS.keys()) | {"IS_DEFINITION"}
    gap_groups = sorted(all_groups - set(group_counts.keys()))

    return VertexPredicateStats(
        vertex=vertex,
        competitor_tf=len(domains_with_triplet),
        top_predicates=predicate_counts.most_common(5),
        top_predicate_groups=group_counts.most_common(3),
        top_objects=[obj for obj, _ in object_counts.most_common(3)],
        gap_predicate_groups=gap_groups,
        overlap_penalty_predicates=overlap_penalty,
    )
