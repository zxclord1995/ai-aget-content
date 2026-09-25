"""
store.py — расположение и чтение/запись библиотеки. Канон — JSONL (1 факт = 1
строка), плоские файлы под library/<vertical>/<entity>/. Всё редактируемо руками
и коммитится в git.

    library/<vertical>/
        taxonomy.yaml            # ручная таксономия ниши (categories -> predicates)
        taxonomy_unmapped.yaml   # новые предикаты с прогонов, ждут разбора человеком
        _generic/                # факты уровня ниши (entity=None)
            facts.jsonl
            corrections.yaml
        <entity_slug>/
            facts.jsonl          # КАНОН: Fact.model_dump_json() построчно
            corrections.yaml     # ручные правки (patch по Fact.id) — см. merge.py
            dropped.jsonl        # DroppedFact: не прошли порог доверия
            sources.jsonl        # CleanDoc-реестр разобранных документов
            facts.xlsx           # генерируемый вид (fact_library/xlsx_io.py)

SQLite (library/<vertical>/index.db) — ПРОИЗВОДНЫЙ индекс для запросов/джойнов,
пересобирается из всех facts.jsonl. Не источник правды: можно удалить.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fact_library import normalize as _norm
from schemas import fact_library as FL

LIBRARY_ROOT = Path(__file__).resolve().parent.parent / "library"


def vertical_dir(vertical: str) -> Path:
    return LIBRARY_ROOT / vertical


def entity_dir(vertical: str, entity: str | None) -> Path:
    return vertical_dir(vertical) / _norm.entity_slug(entity)


def facts_path(vertical: str, entity: str | None) -> Path:
    return entity_dir(vertical, entity) / "facts.jsonl"


def corrections_path(vertical: str, entity: str | None) -> Path:
    return entity_dir(vertical, entity) / "corrections.yaml"


def dropped_path(vertical: str, entity: str | None) -> Path:
    return entity_dir(vertical, entity) / "dropped.jsonl"


def sources_path(vertical: str, entity: str | None) -> Path:
    return entity_dir(vertical, entity) / "sources.jsonl"


def xlsx_path(vertical: str, entity: str | None) -> Path:
    return entity_dir(vertical, entity) / "facts.xlsx"


def taxonomy_path(vertical: str) -> Path:
    return vertical_dir(vertical) / "taxonomy.yaml"


def unmapped_path(vertical: str) -> Path:
    return vertical_dir(vertical) / "taxonomy_unmapped.yaml"


def list_entities(vertical: str) -> list[str | None]:
    """
    Все сущности ниши, у которых реально есть library/<vertical>/<slug>/facts.jsonl
    (включая _generic -> None). Для build_sqlite_index(vertical, ...) — раньше
    каждый per-brand скрипт вызывал его с [ENTITY] (только своя сущность), что
    ПЕРЕЗАПИСЫВАЛО index.db целиком и стирало из индекса все остальные бренды;
    list_entities() даёт полный список, чтобы индекс пересобирался на всех сразу.
    """
    vdir = vertical_dir(vertical)
    if not vdir.exists():
        return []
    out: list[str | None] = []
    for child in sorted(vdir.iterdir()):
        if child.is_dir() and (child / "facts.jsonl").exists():
            out.append(None if child.name == "_generic" else child.name)
    return out


# --------------------------------------------------------------------------- IO


def load_taxonomy(vertical: str) -> dict:
    p = taxonomy_path(vertical)
    if not p.exists():
        return {"categories": {}}
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {"categories": {}}


def brand_names_path(vertical: str) -> Path:
    return vertical_dir(vertical) / "brand_names.yaml"


def load_brand_names(vertical: str) -> dict[str, str]:
    """
    slug (имя папки library/<vertical>/<slug>/) -> отображаемое имя бренда
    (library/<vertical>/brand_names.yaml, ручной, по аналогии с homonyms.yaml/
    taxonomy.yaml). Найденный баг (2026-09-25, прогон legalbet_freebet_bez_depozita):
    generator_feed.py подставлял в текст сырой slug ("bet_m", "betcity") вместо
    имени бренда — Fact.entity у большинства записей library/betting/*/facts.jsonl
    тоже совпадает со slug (не оформлен), так что читать его напрямую тоже не
    решение. Отсутствующий slug — {} (пусто, не KeyError) -> вызывающий код сам
    решает fallback (см. generator_feed.py::_display_name).
    """
    p = brand_names_path(vertical)
    if not p.exists():
        return {}
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return {k: v for k, v in data.items() if isinstance(v, str)}


def load_facts(vertical: str, entity: str | None) -> list["FL.Fact"]:
    p = facts_path(vertical, entity)
    if not p.exists():
        return []
    out: list[FL.Fact] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(FL.Fact.model_validate_json(line))
    return out


def write_facts(vertical: str, entity: str | None, facts: list["FL.Fact"]) -> Path:
    p = facts_path(vertical, entity)
    p.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(facts, key=lambda f: f.id)
    p.write_text("\n".join(f.model_dump_json() for f in ordered) + ("\n" if ordered else ""), encoding="utf-8")
    return p


def write_dropped(vertical: str, entity: str | None, rows: list["FL.DroppedFact"]) -> Path:
    """Снимок отброшенного за ПОСЛЕДНИЙ прогон (перезапись, не история)."""
    p = dropped_path(vertical, entity)
    p.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(rows, key=lambda r: r.id)
    p.write_text("".join(r.model_dump_json() + "\n" for r in ordered), encoding="utf-8")
    return p


def write_sources(vertical: str, entity: str | None, docs: list["FL.CleanDoc"]) -> Path:
    """Реестр разобранных документов (перезаписывается целиком: hash дедуплицирует)."""
    p = sources_path(vertical, entity)
    p.parent.mkdir(parents=True, exist_ok=True)
    seen: dict[str, FL.CleanDoc] = {}
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = FL.CleanDoc.model_validate_json(line)
                seen[d.doc_hash] = d
    for d in docs:
        stub = d.model_copy(update={"text": d.text[:500]})  # реестр, не хранилище текста
        seen[d.doc_hash] = stub
    p.write_text("\n".join(v.model_dump_json() for v in seen.values()) + "\n", encoding="utf-8")
    return p


def load_corrections(vertical: str, entity: str | None) -> dict:
    p = corrections_path(vertical, entity)
    if not p.exists():
        return {}
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def merge_unmapped_predicates(vertical: str, new_predicates: list[tuple[str, str, str]]) -> Path | None:
    """Дописывает новые (category, predicate, label) в taxonomy_unmapped.yaml на ревью."""
    if not new_predicates:
        return None
    p = unmapped_path(vertical)
    data = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else None
    data = data or {"categories": {}}
    cats = data.setdefault("categories", {})
    for category, predicate, label in new_predicates:
        cats.setdefault(category, {}).setdefault(predicate, label)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        "# Автособранные новые предикаты. Разнеси в taxonomy.yaml или удали как мусор.\n"
        + yaml.safe_dump(data, allow_unicode=True, sort_keys=True),
        encoding="utf-8",
    )
    return p


# --------------------------------------------------------------- SQLite (индекс)

_SQLITE_DDL = """
CREATE TABLE facts (
    id TEXT PRIMARY KEY, vertical TEXT, entity TEXT, category TEXT, predicate TEXT,
    value TEXT, unit TEXT, statement_ru TEXT, verification TEXT,
    consensus_count INTEGER, status TEXT, locked INTEGER,
    n_sources INTEGER, n_conflicts INTEGER, first_seen TEXT, last_seen TEXT
);
"""


def build_sqlite_index(vertical: str, entities: list[str | None]) -> Path:
    """Пересобирает library/<vertical>/index.db из facts.jsonl всех переданных сущностей."""
    db_path = vertical_dir(vertical) / "index.db"
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(_SQLITE_DDL)
        for entity in entities:
            for fact in load_facts(vertical, entity):
                conn.execute(
                    "INSERT OR REPLACE INTO facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        fact.id, fact.vertical, fact.entity, fact.category, fact.predicate,
                        fact.value, fact.unit, fact.statement_ru, fact.verification.value,
                        fact.consensus_count, fact.status.value, int(fact.locked),
                        len(fact.source_docs), len(fact.conflicts),
                        fact.first_seen.isoformat(), fact.last_seen.isoformat(),
                    ),
                )
        conn.commit()
    finally:
        conn.close()
    return db_path
