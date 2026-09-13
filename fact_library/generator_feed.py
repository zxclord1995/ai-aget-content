"""
generator_feed.py — проекция фактовой библиотеки в то, что едят генераторы текста
Блоков A/C/D. Отдаёт АТОМАРНЫЙ факт (`ярлык: значение единица`), а НЕ готовое
предложение `statement_ru` — чтобы модель писала свою формулировку, а не копировала
факт целиком (иначе дубли и неестественный текст).

Что берётся: только merge.for_generator — status=ACTIVE и verification OSL/SERP-3+.
CONFLICTED / SERP-1-2 / DELETED в генератор не уходят.

Три формы вывода:
  atomic_facts(...)  -> list[str]   "Размер APK Android: 44.7 МБ"   (для key_facts Блока C)
  pfs_rows(...)      -> list[dict]  {parameter,value,source_url,confidence,...}
                                    (форма PfsRow — для hallucination_audit Блока D)
  as_a5_pfs_section(...) -> dict    FlexibleSection {available,source,data:{rows:[...]}}
                                    (положить в block_a.a5_pfs — тогда C/D/E подхватят
                                     библиотеку без изменений в их коде)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fact_library import merge, store
from schemas import fact_library as FL


def _atomic_value(f: "FL.Fact") -> str:
    """1–3 слова: значение + единица. Без предложения."""
    if f.value_text and f.value_text != f.value:
        core = f.value_text
    else:
        core = f.value + (f" {f.unit}" if f.unit else "")
    return core.strip()


def _load(vertical: str, entity: str | None) -> list["FL.Fact"]:
    return merge.for_generator(store.load_facts(vertical, entity))


def atomic_facts(vertical: str, entity: str | None, *, limit: int = 25, include_generic: bool = True) -> list[str]:
    """`ярлык: значение` по одному на факт. Порядок: OSL раньше SERP-3+, затем по id."""
    facts = _load(vertical, entity)
    if include_generic and entity is not None:
        facts += _load(vertical, None)
    facts.sort(key=lambda f: (f.verification.value != "OSL", f.id))
    out, seen = [], set()
    for f in facts:
        line = f"{f.predicate_label}: {_atomic_value(f)}"
        if line not in seen:
            seen.add(line)
            out.append(line)
        if len(out) >= limit:
            break
    return out


def pfs_rows(vertical: str, entity: str | None, *, limit: int = 25, include_generic: bool = True) -> list[dict]:
    """Форма schemas.block_a.PfsRow — то, с чем сверяется hallucination_audit.matches_pfs."""
    facts = _load(vertical, entity)
    if include_generic and entity is not None:
        facts += _load(vertical, None)
    facts.sort(key=lambda f: (f.verification.value != "OSL", f.id))
    rows: list[dict] = []
    for f in facts[:limit]:
        rows.append(
            {
                "parameter": f.predicate_label,
                "value": _atomic_value(f),
                "source_url": (f.source_docs[0].url or f.source_docs[0].source_file) if f.source_docs else f"library:{f.id}",
                "confidence": 1.0 if f.verification.value == "OSL" else 0.9,
                "duplicates_in_serp": f.consensus_count,
                "source_consensus_count": f.consensus_count,
            }
        )
    return rows


def as_a5_pfs_section(vertical: str, entity: str | None, *, limit: int = 25) -> dict:
    """FlexibleSection-совместимый dict для block_a.a5_pfs (available/source/data)."""
    rows = pfs_rows(vertical, entity, limit=limit)
    return {
        "available": bool(rows),
        "source": f"fact_library/{vertical}/{store._norm.entity_slug(entity)}",
        "data": {"rows": rows},
    }


def merge_into_a5_pfs(block_a, vertical: str, entity: str | None, *, limit: int = 25) -> int:
    """
    Дописывает факты библиотеки в block_a.a5_pfs.data['rows'] (дедуп по parameter,
    существующие OSL-строки PFS не трогаются). Возвращает число добавленных строк.
    Вызывать в project run-скрипте ПОСЛЕ Block A, ПЕРЕД Block C/D.
    """
    section = block_a.a5_pfs
    data = section.data if isinstance(section.data, dict) else {}
    existing = data.get("rows", []) or []
    have = {str(r.get("parameter", "")).lower() for r in existing if isinstance(r, dict)}
    added = [r for r in pfs_rows(vertical, entity, limit=limit) if r["parameter"].lower() not in have]
    section.available = True
    section.data = {**data, "rows": existing + added}
    if not section.source:
        section.source = f"fact_library/{vertical}"
    return len(added)


def derive_target(niche_config) -> tuple[str, str | None]:
    """(vertical, entity) из NicheConfig. entity — из brand_words/main_entity, грубо."""
    vertical = niche_config.niche.vertical
    ef = niche_config.entity_frame
    entity = getattr(ef, "brand", None) or ef.main_entity
    return vertical, entity
