"""
bert_fields.py — код-валидатор E.1/4.1c: 4 BERT-поля Яндекса. Буквальный поиск
слов главного запроса в каждом из 4 полей — countable, не вопрос к модели.

Поле 2 ("Заголовки H1, H2, H3, обрезаны до первых 60 слов") и поле 3 ("первые 60
слов основного контента") требуют выбора конкретного текста-источника — здесь H1 +
content-заголовки Skeleton в порядке следования, и lead + начало первого пассажа
соответственно, как буквально описано в правиле 4.1b ("обычно lead + начало
первого абзаца").
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from agents.block_c import counters as block_c_counters

from schemas import block_e as E

_WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)


def _tokenize(text: str) -> set[str]:
    return set(_WORD_RE.findall(text.lower()))


def _first_n_words(text: str, n: int) -> str:
    words = text.split()
    return " ".join(words[:n])


def build_bert_fields_check(
    *,
    title: str,
    h1: str,
    content_headings: list[str],
    lead_text: str,
    first_passage_text: str,
    meta_description: str,
    query_words: list[str],
) -> "E.BertFieldsCheck":
    headings_field = _first_n_words(" ".join([h1, *content_headings]), 60)
    content_field = _first_n_words(" ".join([lead_text, first_passage_text]), 60)

    fields_source = {
        E.BertField.TITLE: title,
        E.BertField.HEADINGS_H1_H2_60W: headings_field,
        E.BertField.FIRST_60W_CONTENT: content_field,
        E.BertField.META_DESCRIPTION: meta_description,
    }

    fields = []
    for field, text in fields_source.items():
        found_words = _tokenize(text)
        query_found = [w for w in query_words if w.lower() in found_words]
        fields.append(
            E.BertFieldCheck(
                field=field, text_excerpt=text or "(пусто)",
                query_words_expected=query_words, query_words_found=query_found,
            )
        )
    return E.BertFieldsCheck(fields=fields)


def build_sentence_based_check(full_text: str, query_words: list[str]) -> "E.SentenceBasedCheck":
    """
    4.1d: хотя бы одно предложение, где ВСЕ слова запроса встречаются вместе.
    Тот же BM25TP-принцип из 2.2b, но проверяется на уровне всей страницы —
    переиспользует split_sentences() из block_c/counters.py.
    """
    query_l = {w.lower() for w in query_words}
    for sentence in block_c_counters.split_sentences(full_text):
        words = _tokenize(sentence)
        if query_l.issubset(words):
            return E.SentenceBasedCheck(has_single_sentence_with_all_query_words=True, example_sentence=sentence)
    return E.SentenceBasedCheck(has_single_sentence_with_all_query_words=False)
