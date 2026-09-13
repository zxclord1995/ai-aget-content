"""
apply_corrections.py — применить library/<vertical>/<entity>/corrections.yaml к
facts.jsonl БЕЗ повторной LLM-экстракции. Ручная кривая курации: правишь
corrections.yaml -> прогоняешь это -> facts.jsonl/xlsx обновлены, генератор
видит новые/исправленные факты.

    python3 -m fact_library.apply_corrections betting "Лига Ставок"
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fact_library import merge, store, xlsx_io


def apply(vertical: str, entity: str | None) -> tuple[list, list[str]]:
    facts = store.load_facts(vertical, entity)
    corrections = store.load_corrections(vertical, entity)
    if not corrections:
        print(f"corrections.yaml пуст/отсутствует: {store.corrections_path(vertical, entity)}")
        return facts, []
    final, warnings = merge.apply_corrections(facts, corrections, vertical=vertical, entity=entity)
    store.write_facts(vertical, entity, final)
    xlsx_io.export_xlsx(vertical, entity, final)
    return final, warnings


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("usage: python3 -m fact_library.apply_corrections <vertical> [<entity>]")
    vertical = sys.argv[1]
    entity = sys.argv[2] if len(sys.argv) > 2 else None
    final, warnings = apply(vertical, entity)
    for w in warnings:
        print(f"[warn] {w}")
    active = [f for f in final if f.status.value == "ACTIVE"]
    print(f"\nfacts.jsonl: {len(final)} всего, {len(active)} ACTIVE")
    print(f"  {store.facts_path(vertical, entity)}")
    for f in sorted(final, key=lambda x: x.id):
        if f.locked:
            print(f"  🔒 {f.verification.value:7} {f.id} = {f.value_text or f.value}{(' ' + f.unit) if f.unit else ''}")


if __name__ == "__main__":
    main()
