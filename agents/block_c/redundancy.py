"""
redundancy.py — код-проверка (ТЗ 2.5) на дублирование тезисов МЕЖДУ секциями
готовой страницы. Каждый пассаж пишется отдельным вызовом passage_writer без
контекста соседних H2 (ТЗ 2.4) + во многих прогонах весь пул key_facts уходит в
каждый пассаж — из-за этого один и тот же тезис повторяется в разных абзацах.
Ни gate_c_to_d (только Snippet Sentence Score), ни style_antipatterns (пороги
плотности), ни text_hygiene (regex на заглушки) этого не ловят.

Метод — чистые n-gram-шинглы и нормализованные предложения, без LLM:
  - для каждой пары секций: containment = |A ∩ B| / min(|A|, |B|) по 4-словным
    шинглам. containment, а не Jaccard — чтобы короткий пассаж, целиком
    пересказанный внутри длинного, тоже ловился.
  - нормализованное предложение (без пунктуации/регистра/лишних пробелов),
    встречающееся дословно в 2+ секциях — отдельный флаг.

Порог WARNING, не BLOCKING: как и прочие «открытые» пункты финального чек-листа
(density, taxonomy) — диапазон эвристический, жёсткая блокировка держала бы гейт
хронически красным.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import counters as counters_mod

_WORD_RE = re.compile(r"[0-9a-zA-Zа-яёА-ЯЁ]+", re.UNICODE)

# 4 слова подряд — достаточно, чтобы совпадение было содержательным, а не
# случайным пересечением служебных слов; короче начинает срабатывать на
# "для того чтобы получить".
_SHINGLE_N = 4

# containment по шинглам: 0.30 — заметное пересечение формулировок, 0.50 — секции
# в значительной части пересказывают друг друга.
_WARN_CONTAINMENT = 0.30
_STRONG_CONTAINMENT = 0.50

# слишком короткие предложения (приветствия, "Это выгодно.") дают ложные
# «дословные дубли» — не флагуем предложения короче стольких слов.
_MIN_DUP_SENTENCE_WORDS = 6


def _norm_words(text: str) -> list[str]:
    return [w.lower() for w in _WORD_RE.findall(text)]


def _shingles(words: list[str], n: int = _SHINGLE_N) -> set[tuple[str, ...]]:
    if len(words) < n:
        return {tuple(words)} if words else set()
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


def _norm_sentence(sentence: str) -> str:
    return " ".join(_norm_words(sentence))


@dataclass
class RedundantPair:
    label_a: str
    label_b: str
    containment: float
    jaccard: float
    strong: bool


@dataclass
class DuplicateSentence:
    sentence: str
    labels: list[str]


@dataclass
class RedundancyReport:
    redundant_pairs: list[RedundantPair] = field(default_factory=list)
    duplicate_sentences: list[DuplicateSentence] = field(default_factory=list)
    max_pair_containment: float = 0.0

    @property
    def is_clean(self) -> bool:
        return not self.redundant_pairs and not self.duplicate_sentences

    @property
    def has_strong(self) -> bool:
        return any(p.strong for p in self.redundant_pairs)


def build_redundancy_report(
    segments: dict[str, str],
    *,
    shingle_n: int = _SHINGLE_N,
    warn_containment: float = _WARN_CONTAINMENT,
) -> RedundancyReport:
    """segments: {человекочитаемый label -> текст секции}. Пустые тексты игнорируются."""
    items = [(label, text) for label, text in segments.items() if text and text.strip()]
    report = RedundancyReport()

    shingles_by_label: dict[str, set[tuple[str, ...]]] = {
        label: _shingles(_norm_words(text), shingle_n) for label, text in items
    }

    for (label_a, _), (label_b, _) in combinations(items, 2):
        sa, sb = shingles_by_label[label_a], shingles_by_label[label_b]
        if not sa or not sb:
            continue
        inter = len(sa & sb)
        if not inter:
            continue
        containment = inter / min(len(sa), len(sb))
        jaccard = inter / len(sa | sb)
        report.max_pair_containment = max(report.max_pair_containment, containment)
        if containment >= warn_containment:
            report.redundant_pairs.append(
                RedundantPair(
                    label_a=label_a,
                    label_b=label_b,
                    containment=round(containment, 3),
                    jaccard=round(jaccard, 3),
                    strong=containment >= _STRONG_CONTAINMENT,
                )
            )

    # дословно повторяющиеся предложения между секциями
    sentence_labels: dict[str, set[str]] = {}
    for label, text in items:
        seen_here: set[str] = set()
        for sentence in counters_mod.split_sentences(text):
            norm = _norm_sentence(sentence)
            if len(norm.split()) < _MIN_DUP_SENTENCE_WORDS or norm in seen_here:
                continue
            seen_here.add(norm)
            sentence_labels.setdefault(norm, set()).add(label)
    for norm, labels in sentence_labels.items():
        if len(labels) >= 2:
            report.duplicate_sentences.append(
                DuplicateSentence(sentence=norm, labels=sorted(labels))
            )

    report.redundant_pairs.sort(key=lambda p: p.containment, reverse=True)
    report.duplicate_sentences.sort(key=lambda d: len(d.labels), reverse=True)
    return report


def segments_from_block_c(block_c) -> dict[str, str]:
    """Все текстовые секции BlockCArtifact под понятными label'ами."""
    segments: dict[str, str] = {"LEAD": block_c.lead.text}
    for p in block_c.passages:
        segments[f"H2: {p.h2_ref}"] = p.text
    for q in block_c.faq.questions:
        segments[f"FAQ: {q.question}"] = q.answer
    for s in block_c.baseline_sections:
        segments[f"BASE: {s.section_type}"] = s.text
    return segments


def build_from_block_c(block_c) -> RedundancyReport:
    return build_redundancy_report(segments_from_block_c(block_c))
