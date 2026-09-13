"""
migrate_dropped.py — одноразовая миграция под смену политики verify.py (facts с
SERP-1-2 больше не отбрасываются на хранении). Конвертирует уже существующий
dropped.jsonl прошлых прогонов в полноценные Fact, БЕЗ повторной LLM-экстракции —
все данные (цитаты, source_docs) уже есть в DroppedFact.

    python3 -m fact_library.migrate_dropped betting BetCity
    python3 -m fact_library.migrate_dropped betting "Лига Ставок"

После миграции dropped.jsonl этой сущности становится историческим (новые прогоны
build.py пишут в него заново, обычно пусто — см. verify.py).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fact_library import merge, store, xlsx_io
from fact_library.verify import DEFAULT_CONSENSUS_THRESHOLD
from schemas import fact_library as FL
from schemas.common import VerifiedSource


def _dropped_to_fact(vertical: str, entity: str | None, d: "FL.DroppedFact") -> "FL.Fact":
    verification = VerifiedSource.SERP_3_PLUS if d.consensus_count >= DEFAULT_CONSENSUS_THRESHOLD else VerifiedSource.SERP_1_2
    return FL.Fact(
        id=d.id, vertical=vertical, entity=entity, category=d.category, predicate=d.predicate,
        predicate_label=d.predicate_label, value=d.value, unit=d.unit, value_text=d.value_text,
        statement_ru=d.statement_ru, verification=verification, consensus_count=d.consensus_count,
        status=FL.FactStatus.ACTIVE, source_docs=list(d.source_docs),
        first_seen=d.dropped_at, last_seen=d.dropped_at,
    )


def migrate(vertical: str, entity: str | None) -> tuple[int, int]:
    dpath = store.dropped_path(vertical, entity)
    if not dpath.exists():
        print(f"нет {dpath}, нечего мигрировать")
        return 0, 0
    dropped = [FL.DroppedFact.model_validate_json(l) for l in dpath.read_text(encoding="utf-8").splitlines() if l.strip()]
    if not dropped:
        print("dropped.jsonl пуст")
        return 0, 0

    existing = store.load_facts(vertical, entity)
    existing_ids = {f.id for f in existing}
    migrated = [_dropped_to_fact(vertical, entity, d) for d in dropped if d.id not in existing_ids]
    skipped = len(dropped) - len(migrated)

    merged, warns = merge.merge_facts(existing, migrated)
    corrections = store.load_corrections(vertical, entity)
    final, warns2 = merge.apply_corrections(merged, corrections, vertical=vertical, entity=entity)

    store.write_facts(vertical, entity, final)
    xlsx_io.export_xlsx(vertical, entity, final)
    dpath.write_text("", encoding="utf-8")  # старое содержимое уже перенесено

    for w in warns + warns2:
        print(f"[warn] {w}")
    return len(migrated), skipped


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit('usage: python3 -m fact_library.migrate_dropped <vertical> ["<entity>"]')
    vertical = sys.argv[1]
    entity = sys.argv[2] if len(sys.argv) > 2 else None
    migrated, skipped = migrate(vertical, entity)
    active = [f for f in store.load_facts(vertical, entity) if f.status == FL.FactStatus.ACTIVE]
    for_gen = merge.for_generator(store.load_facts(vertical, entity))
    print(f"\nМигрировано: {migrated} (пропущено как уже существующие: {skipped})")
    print(f"facts.jsonl: {len(store.load_facts(vertical, entity))} всего, {len(active)} ACTIVE, "
          f"{len(for_gen)} доступно генератору")


if __name__ == "__main__":
    main()
