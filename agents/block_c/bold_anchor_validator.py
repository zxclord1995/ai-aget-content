"""
bold_anchor_validator.py — код-проверки Bold-anchor (X.1/X.5/X.7 v7.3, 4.2/4.5
v8.2): анатомия фразы, anti-copy (доля отличающихся слов от конкурента),
присутствие и позиция в финальном тексте пассажа. Чистый код (ТЗ 2.5) — ни одна
из этих проверок не вопрос к модели: длина, наличие кавычек/связок в начале,
буквальное вхождение — всё считается.

Матчинг H2 -> Bold-anchor (agents/block_c/pipeline.py) — отдельная задача от
самой проверки анатомии/anti-copy здесь: этот файл принимает уже назначенную
пару (anchor_text, passage_text) и оценивает качество, не решает, кто кому
назначен.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

_WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)
_SENTENCE_SPLIT_RE = re.compile(r"[.!?\n]+")

# X.1/4.2: не Bold-anchor, если начинается с этих связок — Google/Яндекс режут
# сниппет с начала, подчинительная связка в начале не формирует цельный ответ.
_BANNED_START_CONNECTORS: tuple[str, ...] = (
    "это", "при этом", "но", "однако", "таким образом", "итак", "следовательно",
)

_MIN_ANCHOR_WORDS = 4
_MAX_ANCHOR_WORDS = 22


def _tokenize(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


def _split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT_RE.split(text) if s.strip()]


def validate_anchor_anatomy(anchor: str) -> tuple[bool, list[str]]:
    """
    Правило X.1 (v7.3) / 4.2 (v8.2): длина 4-22 слов (оптимум 8-14), не в
    кавычках, не начинается с подчинительной связки.
    """
    problems: list[str] = []
    words = anchor.split()
    if not (_MIN_ANCHOR_WORDS <= len(words) <= _MAX_ANCHOR_WORDS):
        problems.append(f"длина {len(words)} слов вне диапазона {_MIN_ANCHOR_WORDS}-{_MAX_ANCHOR_WORDS}")
    if anchor.strip().startswith(("«", '"', "'", "„")) or anchor.strip().endswith(("»", '"', "'", "“")):
        problems.append("обёрнута в кавычки — часто отбрасывается при формировании сниппета")
    first_words_l = anchor.strip().lower()
    for connector in _BANNED_START_CONNECTORS:
        if first_words_l.startswith(connector):
            problems.append(f"начинается со связки {connector!r} — Google/Яндекс режут сниппет с начала")
            break
    return not problems, problems


def check_anti_copy(our_anchor: str, competitor_anchor: str) -> float:
    """
    Правило X.5/4.5 anti-copy: доля слов our_anchor, ОТСУТСТВУЮЩИХ у конкурента
    (не пересекающихся по множеству слов) — норма >=30%. Дословное совпадение
    даёт 0%, полностью другой набор слов — 100%.
    """
    our_words = set(_tokenize(our_anchor))
    competitor_words = set(_tokenize(competitor_anchor))
    if not our_words:
        return 0.0
    differing = our_words - competitor_words
    return round(100 * len(differing) / len(our_words), 2)


def find_anchor_in_passage(anchor: str, passage_text: str, *, max_sentence_position: int = 3) -> bool:
    """
    Правило X.7/4.2: anchor должен буквально встречаться в тексте пассажа, в
    первых max_sentence_position предложениях. Буквальное — case-insensitive,
    без учёта пунктуации (как и остальные citation-проверки Блока C).
    """
    anchor_words = _tokenize(anchor)
    if not anchor_words:
        return False
    n = len(anchor_words)
    for sentence in _split_sentences(passage_text)[:max_sentence_position]:
        s_words = _tokenize(sentence)
        if any(s_words[i : i + n] == anchor_words for i in range(len(s_words) - n + 1)):
            return True
    return False
