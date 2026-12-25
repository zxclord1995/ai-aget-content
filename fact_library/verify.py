"""
verify.py — list[ExtractedFact] -> (list[Fact], list[DroppedFact], new_predicates).
Чистый код: подсчёт независимых источников + сверка с официальным доменом
(ТЗ 2.5 — «проверка, сводимая к сравнению/счёту»). Уровни доверия — тот же
словарь VerifiedSource и тот же порог >=3, что pfs_builder.py / hallucination_audit.py.

ИСТОРИЯ РЕШЕНИЯ (важно не откатить случайно): до этого модуль ОТБРАСЫВАЛ в
dropped.jsonl всё, что не набрало OSL/SERP-3+ на этапе хранения — эмпирически (два
живых прогона, BetCity и Лига Ставок) это резало 60-95% реально извлечённых фактов
С РЕАЛЬНЫМИ ЦИТАТАМИ ещё до того, как текст вообще писался, и генератор был
вынужден оставлять [TODO]-заглушки там, где факт физически существовал в
dropped.jsonl. Настоящая верификация "не соврал ли текст" и так делается ПОСЛЕ
генерации — agents/block_d/hallucination_audit.py (по каждому триплету факта,
реально попавшего в текст) и agents/block_e/consensus_check_agent.py (риск фактов
вне консенсуса, LLM). Двойной додекс — сначала резать на входе, потом ещё раз
проверять на выходе — не нужен: он просто не давал Block D/E увидеть материал.

Текущее правило: КАЖДЫЙ факт с >=1 реальным источником (это всегда так — RawFact
без quote не создаётся) сохраняется как Fact с честным уровнем доверия
(OSL/SERP-3+/SERP-1-2). Ничего не отбрасывается по слабости консенсуса —
`threshold` только определяет ГРАНИЦУ между SERP-3+ и SERP-1-2 в самом факте,
не решает, попадёт ли факт в библиотеку. Слабый уровень виден и в facts.jsonl,
и в generator_feed — вниз по пайплайну сам текст и его аудит решают, что с ним
делать. DroppedFact/dropped.jsonl оставлены в схеме на защитный случай (группа
без единого источника) — на практике почти всегда пустые.

Конфликт: CONFLICTED только когда альтернативное значение НЕ СЛАБЕЕ основного
(столько же или больше независимых доменов) — то есть когда правда неочевидна.
Если альтернатива явно слабее (меньше доменов, не official), она остаётся видна
в conflicts[], но статус не понижается — реальное большинство схожих по смыслу,
но по-разному сформулированных ответов (перечисления способов оплаты и т.п.)
не должно тонуть в CONFLICTED только из-за разной формулировки (ограничение
пока не решено — backlog fact_library п.3, тип enum). В генератор CONFLICTED-факт
не отдаётся, пока не разрешишь в corrections.yaml.
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fact_library import normalize as _norm
from schemas import fact_library as FL
from schemas.common import VerifiedSource

DEFAULT_CONSENSUS_THRESHOLD = 3

_WS_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[^\w\s./+-]", re.UNICODE)


def _consensus_key(f: "FL.ExtractedFact") -> str:
    """Ключ, по которому два факта считаются «одним и тем же значением». Словарь
    да/нет-формулировок — в normalize.canon_bool(), общий с канонизацией value
    самого факта (не дублируем здесь, см. normalize.py)."""
    if _norm._DIGIT_GROUP_RE.match(f.value):
        return f"num:{f.value}|{(f.unit or '').lower()}"
    raw = (f.value_text or f.value).strip().lower()
    as_bool = _norm.canon_bool(raw)
    if as_bool == "да":
        return "bool:yes"
    if as_bool == "нет":
        return "bool:no"
    raw = _PUNCT_RE.sub(" ", raw)
    raw = _WS_RE.sub(" ", raw).strip()
    return f"text:{raw}"


def _independent_domains(docs: list["FL.SourceDoc"]) -> set[str]:
    """Домен как признак независимости источника; нет домена — имя файла как прокси."""
    return {(d.domain or d.source_file).lower() for d in docs}


class _ValueGroup:
    __slots__ = ("key", "facts", "docs")

    def __init__(self, key: str) -> None:
        self.key = key
        self.facts: list[FL.ExtractedFact] = []
        self.docs: list[FL.SourceDoc] = []

    @property
    def domains(self) -> set[str]:
        return _independent_domains(self.docs)

    @property
    def has_official(self) -> bool:
        return any(d.is_official for d in self.docs)

    def best_fact(self) -> "FL.ExtractedFact":
        return max(self.facts, key=lambda f: len(f.statement_ru))

    def rank(self) -> tuple:
        return (self.has_official, len(self.domains), len(self.docs))

    def verification(self, threshold: int) -> "VerifiedSource":
        if self.has_official:
            return VerifiedSource.OSL
        if len(self.domains) >= threshold:
            return VerifiedSource.SERP_3_PLUS
        if len(self.domains) >= 1:
            return VerifiedSource.SERP_1_2
        return VerifiedSource.UNVERIFIED


def verify_facts(
    extracted: list["FL.ExtractedFact"],
    *,
    vertical: str,
    entity: str | None,
    threshold: int = DEFAULT_CONSENSUS_THRESHOLD,
) -> tuple[list["FL.Fact"], list["FL.DroppedFact"], list[tuple[str, str, str]]]:
    by_id: dict[str, list[FL.ExtractedFact]] = defaultdict(list)
    for f in extracted:
        fid = _norm.fact_id(entity=entity, category=f.category, predicate=f.predicate)
        by_id[fid].append(f)

    facts: list[FL.Fact] = []
    dropped: list[FL.DroppedFact] = []
    new_predicates: list[tuple[str, str, str]] = []

    for fid, group in sorted(by_id.items()):
        if any(f.is_new_predicate for f in group):
            sample = next(f for f in group if f.is_new_predicate)
            new_predicates.append((sample.category, sample.predicate, sample.predicate_label))

        groups: dict[str, _ValueGroup] = {}
        for f in group:
            vg = groups.setdefault(_consensus_key(f), _ValueGroup(_consensus_key(f)))
            vg.facts.append(f)
            vg.docs.append(f.source_doc)

        ordered = sorted(groups.values(), key=lambda g: g.rank(), reverse=True)
        primary = ordered[0]
        rest = ordered[1:]
        best = primary.best_fact()
        verification = primary.verification(threshold)

        if len(primary.domains) < 1:
            # Защитный случай, практически недостижим: RawFact/ExtractedFact всегда
            # несёт source_doc, так что domains у любой группы >= 1. Оставлено, чтобы
            # DroppedFact/dropped.jsonl не были мёртвым кодом при изменении данных выше.
            dropped.append(
                FL.DroppedFact(
                    id=fid, category=best.category, predicate=best.predicate,
                    predicate_label=best.predicate_label, value=best.value, unit=best.unit,
                    value_text=best.value_text, statement_ru=best.statement_ru,
                    consensus_count=0, reason="0 источников — не должно происходить",
                    source_docs=list(primary.docs),
                )
            )
            continue

        conflicts = [
            FL.ConflictValue(
                value=g.best_fact().value, unit=g.best_fact().unit,
                value_text=g.best_fact().value_text,
                consensus_count=len(g.domains), source_docs=list(g.docs),
            )
            for g in rest
        ]
        # Конфликт — когда альтернатива НЕ СЛАБЕЕ основного значения (столько же или
        # больше независимых доменов, либо тоже official) — т.е. правда неочевидна.
        # Явно более слабая альтернатива остаётся в conflicts[] для справки, но не
        # понижает статус (см. докстринг модуля).
        contested = any(
            len(g.domains) >= len(primary.domains) or g.has_official for g in rest
        )
        status = FL.FactStatus.CONFLICTED if contested else FL.FactStatus.ACTIVE

        facts.append(
            FL.Fact(
                id=fid, vertical=vertical, entity=entity,
                category=best.category, predicate=best.predicate, predicate_label=best.predicate_label,
                value=best.value, unit=best.unit, value_text=best.value_text,
                statement_ru=best.statement_ru,
                verification=verification, consensus_count=len(primary.domains),
                status=status, source_docs=list(primary.docs), conflicts=conflicts,
            )
        )

    return facts, dropped, new_predicates
