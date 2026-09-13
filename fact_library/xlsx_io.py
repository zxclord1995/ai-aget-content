"""
xlsx_io.py — генерируемый вид library/<vertical>/<entity>/facts.xlsx и обратный
импорт правок в corrections.yaml.

facts.xlsx — ТОЛЬКО вид для чтения/правки, не источник правды. Правишь ячейки в
Excel, ставишь locked=TRUE в строках, которые зафиксировал, сохраняешь, затем
import_xlsx_to_corrections() сравнивает с facts.jsonl и дописывает отличия в
corrections.yaml (существующие правки не затирает). Следующий build.py применит их.
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml
from openpyxl import Workbook, load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fact_library import store
from schemas import fact_library as FL

_COLUMNS = [
    "id", "category", "predicate", "predicate_label", "statement_ru", "value", "unit",
    "value_text", "verification", "consensus_count", "status", "locked",
    "n_sources", "sources", "conflicts", "note",
]
_EDITABLE = {
    "category", "predicate", "predicate_label", "statement_ru", "value", "unit",
    "value_text", "verification", "consensus_count", "status", "locked", "note",
}


def _row_for(fact: "FL.Fact") -> dict:
    return {
        "id": fact.id, "category": fact.category, "predicate": fact.predicate,
        "predicate_label": fact.predicate_label, "statement_ru": fact.statement_ru,
        "value": fact.value, "unit": fact.unit or "", "value_text": fact.value_text or "",
        "verification": fact.verification.value, "consensus_count": fact.consensus_count,
        "status": fact.status.value, "locked": "TRUE" if fact.locked else "FALSE",
        "n_sources": len(fact.source_docs),
        "sources": ", ".join(sorted({(d.domain or d.source_file) for d in fact.source_docs})),
        "conflicts": " | ".join(
            f"{c.value}{(' ' + c.unit) if c.unit else ''} [{c.consensus_count}]" for c in fact.conflicts
        ),
        "note": fact.note or "",
    }


def export_xlsx(vertical: str, entity: str | None, facts: list["FL.Fact"]) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "facts"
    ws.append(_COLUMNS)
    for fact in sorted(facts, key=lambda f: f.id):
        r = _row_for(fact)
        ws.append([r[c] for c in _COLUMNS])
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for col in ("E", "O"):
        ws.column_dimensions[col].width = 60
    path = store.xlsx_path(vertical, entity)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def _canon(value) -> str:
    return "" if value is None else str(value).strip()


def import_xlsx_to_corrections(vertical: str, entity: str | None, xlsx: str | Path | None = None) -> tuple[Path, list[str]]:
    """Сравнивает facts.xlsx с facts.jsonl, дописывает отличия в corrections.yaml."""
    xlsx = Path(xlsx) if xlsx else store.xlsx_path(vertical, entity)
    wb = load_workbook(xlsx, read_only=True, data_only=True)
    ws = wb["facts"] if "facts" in wb.sheetnames else wb.active
    rows = list(ws.iter_rows(values_only=True))
    header = [str(h) for h in rows[0]]

    by_id = {f.id: f for f in store.load_facts(vertical, entity)}
    corrections = store.load_corrections(vertical, entity)
    notes: list[str] = []

    for raw in rows[1:]:
        row = dict(zip(header, raw))
        fid = _canon(row.get("id"))
        if not fid:
            continue
        fact = by_id.get(fid)
        patch: dict = {}
        for field in _EDITABLE:
            if field not in row:
                continue
            new = _canon(row[field])
            if field == "locked":
                new_bool = new.upper() in ("TRUE", "1", "YES", "ДА")
                if fact is None or new_bool != fact.locked:
                    patch["locked"] = new_bool
                continue
            if field == "consensus_count":
                if new and (fact is None or new != str(fact.consensus_count)):
                    patch["consensus_count"] = int(float(new))
                continue
            cur = "" if fact is None else _canon(getattr(fact, field, "") if field != "verification" else fact.verification.value)
            if field == "status" and fact is not None:
                cur = fact.status.value
            if new != cur:
                patch[field] = new or None
        if patch:
            merged = {**corrections.get(fid, {}), **patch}
            corrections[fid] = merged
            notes.append(f"{fid}: {sorted(patch)}")

    path = store.corrections_path(vertical, entity)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "# Ручные правки поверх автоизвлечения. Ключ = Fact.id. Применяются последними.\n"
        "# Поля: value unit value_text statement_ru predicate_label category predicate\n"
        "#        verification(OSL/SERP-3+/SERP-1-2/OWN/UNVERIFIED) status(ACTIVE/CONFLICTED/\n"
        "#        STALE/SUPERSEDED/DELETED) locked(bool) consensus_count(int) note\n"
        + yaml.safe_dump(corrections, allow_unicode=True, sort_keys=True),
        encoding="utf-8",
    )
    return path, notes
