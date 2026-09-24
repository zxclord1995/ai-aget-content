"""
merge.py — идемпотентное слияние фактов в facts.jsonl + применение corrections.yaml.
Чистый код, детерминированно.

Порядок на каждом прогоне build.py:
    1. merge_facts(existing_facts, incoming_facts)  — свежий прогон поверх канона
    2. apply_corrections(merged, corrections.yaml)  — ручные правки последними, всегда

Правила merge_facts:
  - id новый                -> добавить
  - id есть, locked=False   -> обновить value/unit/verification/consensus/status/
                               statement/conflicts из свежего; source_docs — объединение
                               по doc_hash; first_seen = min, last_seen = max
  - id есть, locked=True     -> значение/verification/status НЕ трогать; только
                               дописать новые source_docs и обновить last_seen
  - id есть, свежего нет     -> оставить как есть

corrections.yaml — {Fact.id: {поле: значение, ...}}. Разрешённые поля:
  value, unit, value_text, statement_ru, predicate_label, category, predicate,
  verification (OSL/SERP-3+/SERP-1-2/OWN/UNVERIFIED), status (ACTIVE/CONFLICTED/
  STALE/SUPERSEDED/DELETED), locked (bool), consensus_count (int), note (str).
Если id в corrections не найден, но заданы value и statement_ru — создаётся ручной
факт (category/predicate берутся из id вида entity/category/predicate,
verification по умолчанию OWN, locked=True).
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from schemas import fact_library as FL
from schemas.common import VerifiedSource

_CORRECTABLE = {
    "value", "unit", "value_text", "statement_ru", "predicate_label", "category",
    "predicate", "verification", "status", "locked", "consensus_count", "note",
}
# До этой правки — только (OSL, SERP_3_PLUS). SERP_1_2 (факт с одной реальной
# цитатой) добавлен по итогам двух живых прогонов (BetCity, Лига Ставок): порог
# ниже не нужен как ФИЛЬТР генератора — реальная проверка того, что попало в
# текст, всё равно происходит ПОСЛЕ генерации (hallucination_audit.py по
# триплетам, consensus_check_agent.py по риску) и не должна дублироваться здесь
# отбрасыванием сырья до того, как писатель его увидел. См. verify.py docstring.
_GENERATOR_OK = (VerifiedSource.OSL, VerifiedSource.SERP_3_PLUS, VerifiedSource.SERP_1_2)


def _dedup_docs(docs: list["FL.SourceDoc"]) -> list["FL.SourceDoc"]:
    seen: dict[tuple[str, str], FL.SourceDoc] = {}
    for d in docs:
        seen.setdefault((d.doc_hash, d.quote[:120]), d)
    return list(seen.values())


def merge_facts(existing: list["FL.Fact"], incoming: list["FL.Fact"]) -> tuple[list["FL.Fact"], list[str]]:
    warnings: list[str] = []
    by_id: dict[str, FL.Fact] = {f.id: f.model_copy(deep=True) for f in existing}

    for new in incoming:
        cur = by_id.get(new.id)
        if cur is None:
            by_id[new.id] = new.model_copy(deep=True)
            continue

        merged_docs = _dedup_docs(cur.source_docs + new.source_docs)
        last_seen = max(cur.last_seen, new.last_seen)

        if cur.locked:
            cur.source_docs = merged_docs
            cur.last_seen = last_seen
            if new.verification in _GENERATOR_OK and cur.verification not in _GENERATOR_OK:
                warnings.append(f"{new.id}: свежий прогон дал {new.verification.value}, но факт locked — значение не обновлено")
            by_id[new.id] = cur
            continue

        cur.value = new.value
        cur.unit = new.unit
        cur.value_text = new.value_text
        cur.statement_ru = new.statement_ru
        cur.predicate_label = new.predicate_label
        cur.verification = new.verification
        cur.consensus_count = new.consensus_count
        cur.status = new.status
        cur.conflicts = new.conflicts
        cur.source_docs = merged_docs
        cur.first_seen = min(cur.first_seen, new.first_seen)
        cur.last_seen = last_seen
        by_id[new.id] = cur

    return list(by_id.values()), warnings


def _coerce(field: str, value):
    if field == "verification":
        return VerifiedSource(value)
    if field == "status":
        return FL.FactStatus(value)
    if field == "locked":
        return bool(value)
    if field == "consensus_count":
        return int(value)
    return value


def apply_corrections(
    facts: list["FL.Fact"], corrections: dict, *, vertical: str = "betting", entity: str | None = None
) -> tuple[list["FL.Fact"], list[str]]:
    warnings: list[str] = []
    by_id: dict[str, FL.Fact] = {f.id: f.model_copy(deep=True) for f in facts}
    today = datetime.now(timezone.utc).date()

    for fid, patch in (corrections or {}).items():
        if not isinstance(patch, dict):
            warnings.append(f"corrections[{fid}]: ожидался словарь полей, пропущено")
            continue
        unknown = set(patch) - _CORRECTABLE
        if unknown:
            warnings.append(f"corrections[{fid}]: неизвестные поля проигнорированы: {sorted(unknown)}")

        target = by_id.get(fid)
        if target is None:
            if ("value" in patch or "value_text" in patch) and "statement_ru" in patch:
                parts = fid.split("/")
                fact_entity = entity if entity is not None else (None if parts[0] == "_generic" else parts[0])
                value = str(patch.get("value") or patch.get("value_text"))
                target = FL.Fact(
                    id=fid, vertical=vertical,
                    entity=fact_entity,
                    category=patch.get("category", parts[1] if len(parts) > 1 else "OTHER"),
                    predicate=patch.get("predicate", parts[2] if len(parts) > 2 else "manual"),
                    predicate_label=patch.get("predicate_label", "ручной факт"),
                    value=value, unit=patch.get("unit"), value_text=patch.get("value_text"),
                    statement_ru=str(patch["statement_ru"]),
                    verification=VerifiedSource(patch.get("verification", "OWN")),
                    status=FL.FactStatus(patch.get("status", "ACTIVE")),
                    locked=bool(patch.get("locked", True)),
                    note=patch.get("note"),
                )
                by_id[fid] = target
                continue
            warnings.append(f"corrections[{fid}]: id не найден и недостаточно полей для ручного факта — пропущено")
            continue

        for field, raw in patch.items():
            if field not in _CORRECTABLE:
                continue
            try:
                setattr(target, field, _coerce(field, raw))
            except (ValueError, KeyError) as exc:
                warnings.append(f"corrections[{fid}].{field}: не применено ({exc})")
        target.last_seen = max(target.last_seen, today)
        by_id[fid] = target

    return list(by_id.values()), warnings


def for_generator(facts: list["FL.Fact"]) -> list["FL.Fact"]:
    """Что можно отдавать в генератор текста: ACTIVE + любой уровень доверия из
    _GENERATOR_OK (OSL/SERP-3+/SERP-1-2 — все три, см. verify.py docstring)."""
    return [f for f in facts if f.status == FL.FactStatus.ACTIVE and f.verification in _GENERATOR_OK]
