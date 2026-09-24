"""
accept_gate.py — Ф12 Accept(p) (SPEC-перестройка legalbet-text, §8 "Приёмка на
уровне пассажа", таблица приёмов §7 строка #13 — единственный пункт списка
приёмов, у которого не было своей фазы/подраздела в плане внедрения
legalbet-skill, reflective-soaring-dusk.md; добавлено отдельным заходом
2026-09-25 по прямому запросу оператора).

Идея: каждый пассаж должен реально что-то ПРИБАВЛЯТЬ к уже написанной части
страницы, а не быть переписыванием ради объёма ("F-ENTITY-045 PassageEmbed" —
абзац как самодостаточный смысловой блок; см. 03-muvera-retrieval-rulebook.md
Layer 9 про то, что YMYL оценивается на уровне чанка, не всей страницы).

    Accept(p) = (ΔSubIntent(p) >= 1) OR (ΔEntity(p) >= 2) OR (ΔFact_с_числом(p) >= 1)

Δ — прирост ОТНОСИТЕЛЬНО уже написанной части страницы (в порядке подачи:
LEAD, затем content-пассажи по Skeleton, затем FAQ, затем baseline-секции),
не абсолютное количество внутри самого пассажа.

ЧЕСТНАЯ ОГОВОРКА (реализовано частично, осознанно): ΔSubIntent(p) здесь не
считается. subintent_inventory (agents/block_a/semantic_gap_agent.py::
SubintentRow) существует только как промежуточный результат ОДНОГО LLM-вызова
внутри Block B (_gap_differentiator_candidates), схлопывается в агрегированные
счётчики (schemas/block_b.schema.py::SubintentCoverage.core_closed/
peripheral_closed) и нигде не сохраняется как список "подинтент -> закрывающий
заголовок" — Block E физически не может восстановить, какой ИМЕННО подинтент
закрывает какой конкретный пассаж. Протащить сырой список через B->C->E —
отдельная, более крупная правка схемы (SubintentRow пришлось бы стать частью
персистентного артефакта, не только локальной переменной build_block_b_
artifact), не входит в этот заход. Accept(p) здесь — двучленный OR
(ΔEntity>=2 OR ΔFact_с_числом>=1), не полная тройная формула Ф12. Это
ОСЛАБЛЯЕТ проверку (реже отсекает пассажи, которые добавляют только новый
подинтент без новой сущности/числа), не усиливает её ложно — тот же принцип
"лучше пропустить часть случаев, чем ложно сработать", что уже используется
в agents/block_d/hallucination_audit.find_inconsistent_counts.

Метод — код, без нового LLM-вызова (план, табличная строка #13: "читает уже
существующий вывод passage_auditor_agent, новых вызовов не требует"). В
реализации оказалось честнее работать прямо по тексту пассажей, чем по
выводу passage_auditor_agent — у SemanticAuditResult нет счётчика
сущностей/чисел на пассаж, который можно было бы просто прочитать; считать
их пришлось бы всё равно кодом, что и делает этот модуль напрямую.

WARNING, не блокер — как и все остальные новые пороги этого захода
(1.3/1.4/1.8/2.4 и т.д.): формула сама помечена `[ГИП]` в SPEC, калибровки на
реальных прогонах не было.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agents.block_c import counters as block_c_counters_mod

_NUMBER_RE = re.compile(r"\d[\d\s]*(?:[.,]\d+)?")
_STRIP_PUNCT = ".,!?:;\"'()«»—-"


def _distinct_numbers(text: str) -> set[str]:
    return {n.replace(" ", "") for n in _NUMBER_RE.findall(text)}


def _distinct_entities(text: str) -> set[str]:
    """
    Заглавная буква не в начале предложения — та же эвристика, что
    agents/block_e/style_antipatterns._count_named_entities, но собирает
    МНОЖЕСТВО нормализованных строк для сравнения Δ, а не просто счётчик.
    """
    entities: set[str] = set()
    for sentence in block_c_counters_mod.split_sentences(text):
        words = sentence.split()
        for w in words[1:]:
            w_clean = w.strip(_STRIP_PUNCT)
            if w_clean and w_clean[0].isupper():
                entities.add(w_clean.lower())
    return entities


@dataclass(frozen=True)
class PassageAcceptResult:
    label: str
    accepted: bool
    delta_entity: int
    delta_fact: int


def compute_passage_accept(ordered_passages: list[tuple[str, str]]) -> list[PassageAcceptResult]:
    """
    ordered_passages — [(label, text), ...] СТРОГО в порядке подачи на
    странице (см. докстринг модуля). Δ считается относительно объединения
    ВСЕХ предыдущих записей списка — не исходного текста конкурентов и не
    страницы целиком.
    """
    seen_entities: set[str] = set()
    seen_numbers: set[str] = set()
    results: list[PassageAcceptResult] = []
    for label, text in ordered_passages:
        entities = _distinct_entities(text)
        numbers = _distinct_numbers(text)
        delta_entity = len(entities - seen_entities)
        delta_fact = len(numbers - seen_numbers)
        results.append(PassageAcceptResult(
            label=label, accepted=(delta_entity >= 2 or delta_fact >= 1),
            delta_entity=delta_entity, delta_fact=delta_fact,
        ))
        seen_entities |= entities
        seen_numbers |= numbers
    return results


def ordered_passages_from_block_c(block_c: "object") -> list[tuple[str, str]]:
    """
    (label, text) в порядке подачи: LEAD -> content-пассажи (Skeleton-порядок,
    block_c.passages уже в этом порядке) -> FAQ -> baseline-секции. Тот же
    порядок, что agents/block_e/aggregator._full_page_text собирает в одну
    строку — здесь размечен по источникам, а не склеен, чтобы считать Δ
    ПОШАГОВО, не по странице целиком.
    """
    items: list[tuple[str, str]] = [("LEAD", block_c.lead.text)]
    items += [(p.h2_ref, p.text) for p in block_c.passages]
    items += [(f"FAQ: {q.question}", q.answer) for q in block_c.faq.questions]
    items += [(b.section_type, b.text) for b in block_c.baseline_sections]
    return items
