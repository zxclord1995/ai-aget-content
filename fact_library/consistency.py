"""
consistency.py — Ф27 в межстраничном изводе (SPEC-перестройка legalbet-text,
"site-wide fact confidence"): готовый текст страницы сверяется с канонической
записью fact_library (facts.jsonl), не только сам с собой (это уже делает
agents/block_d/hallucination_audit.find_inconsistent_counts — та же идея
внутри одной страницы). Один и тот же locked/high-consensus факт с другим
числом на другой странице обнуляет доверие ко всему домену, не к одной статье
(02-mozg, "site-wide fact confidence").

Метод: для каждого ACTIVE-факта с locked=True либо consensus_count>=min_consensus
и числовым value ищем в тексте страницы упоминания predicate_label; если рядом
(в окне ±window символов) встречается число, отличное от канона — расхождение.
Проверка по одному факту прекращается на первом найденном несовпадении — этого
достаточно, чтобы показать пример оператору, не нужен полный список повторов.

Чистый код (regex + сравнение строк, ТЗ 2.5) — не LLM. Не NER/не морфология:
predicate_label ищется буквальной подстрокой, поэтому не поймает все словоформы
(тот же осознанный компромисс, что у title_h2_alignment.py и hallucination_
audit.find_inconsistent_counts).
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fact_library import store as store_mod
from schemas import fact_library as FL

_NUMBER_RE = re.compile(r"\d[\d\s]*(?:[.,]\d+)?")
_DEFAULT_WINDOW = 60


@dataclass(frozen=True)
class ConsistencyMismatch:
    fact_id: str
    predicate_label: str
    canonical_value: str
    found_values: list[str]
    context: str


def _numeric_token(value: str) -> str | None:
    m = _NUMBER_RE.search(value)
    return m.group(0).replace(" ", "") if m else None


def check_facts_against_text(
    facts: "list[FL.Fact]", page_text: str, *, min_consensus: int = 2, window: int = _DEFAULT_WINDOW,
) -> list[ConsistencyMismatch]:
    """Чистое ядро проверки — без обращения к диску, отдельно тестируется
    (fact_library/store.py читает library/<vertical>/, путь не параметризуем
    в тестах без монкипатча; сравнение само по себе от диска не зависит)."""
    mismatches: list[ConsistencyMismatch] = []
    for fact in facts:
        if fact.status != FL.FactStatus.ACTIVE:
            continue
        if not (fact.locked or fact.consensus_count >= min_consensus):
            continue
        canonical = _numeric_token(fact.value)
        if canonical is None:
            continue
        label = (fact.predicate_label or fact.predicate).strip()
        if not label:
            continue

        for m in re.finditer(re.escape(label), page_text, re.IGNORECASE):
            start, end = max(0, m.start() - window), min(len(page_text), m.end() + window)
            window_text = page_text[start:end]
            nearby = {n.replace(" ", "") for n in _NUMBER_RE.findall(window_text)}
            if nearby and canonical not in nearby:
                mismatches.append(ConsistencyMismatch(
                    fact_id=fact.id, predicate_label=label, canonical_value=canonical,
                    found_values=sorted(nearby), context=window_text.strip(),
                ))
                break  # один пример на факт достаточен

    return mismatches


def check_page_against_library(
    *,
    vertical: str,
    entity: str | None,
    page_text: str,
    min_consensus: int = 2,
    window: int = _DEFAULT_WINDOW,
    include_generic: bool = True,
) -> list[ConsistencyMismatch]:
    """Точка входа для aggregator.py — читает library/<vertical>/ с диска и
    делегирует сравнение check_facts_against_text()."""
    facts: list["FL.Fact"] = list(store_mod.load_facts(vertical, entity)) if entity else []
    if include_generic:
        facts += store_mod.load_facts(vertical, None)
    if not facts:
        return []
    return check_facts_against_text(facts, page_text, min_consensus=min_consensus, window=window)
