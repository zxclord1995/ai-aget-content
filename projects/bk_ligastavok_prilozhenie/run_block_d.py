"""
Block D для /shkola-bettinga/prilozhenie-liga-stavok-skachat-na-android-i-ios/
(Лига Ставок) — РЕАЛЬНАЯ генерация триплетов через headless Claude, 1 вызов на
content-пассаж Block C.

Verified_Source триплетов сверяется с ДВУМЯ источниками:
  - a5_pfs (здесь = факты фактовой библиотеки, gf.pfs_rows) — matches_pfs;
  - body_text 8 страниц конкурентов (a6_csm) — SERP-3+/SERP-1-2.
В отличие от прогона BetCity, оба источника реально доступны.

Запуск: cd "AI agent content" && python3 projects/bk_ligastavok_prilozhenie/run_block_d.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_d import triplet_generator_agent as TGA
from agents.block_d import pipeline as block_d_pipeline
from fact_library import generator_feed as gf

from schemas import block_a as A
from schemas import block_c as C

_PROJECT_DIR = Path(__file__).resolve().parent
_CHECKPOINT_DIR = _PROJECT_DIR / "checkpoints"
PAGE_SLUG = "/shkola-bettinga/prilozhenie-liga-stavok-skachat-na-android-i-ios/"


class _LoggingTripletGeneratorClient:
    def __init__(self, inner): self._inner = inner
    def generate_triplets(self, *, heading: str, **kw):
        print(f"  [triplet_generator] {heading!r} ...", flush=True)
        return self._inner.generate_triplets(heading=heading, **kw)


def main() -> None:
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))
    block_c = C.BlockCArtifact.model_validate_json((_CHECKPOINT_DIR / "block_c.json").read_text(encoding="utf-8"))

    sec = gf.as_a5_pfs_section("betting", "Лига Ставок", limit=30)
    block_a.a5_pfs = A.FlexibleSection(available=sec["available"], source=sec["source"], data=sec["data"])
    lib_pfs = gf.pfs_rows("betting", "Лига Ставок", limit=30)

    print(f"=== Block D (Лига Ставок): triplets + {len(lib_pfs)} PFS-строк библиотеки ===", flush=True)
    print(f"Content-пассажей: {len(block_c.passages)}", flush=True)

    triplet_generator = _LoggingTripletGeneratorClient(TGA.HeadlessTripletGeneratorClient())

    block_d, gate_d = block_d_pipeline.run_block_d(
        page_slug=PAGE_SLUG, block_a=block_a, block_c=block_c,
        triplet_generator=triplet_generator, revision=1, extra_pfs_rows=lib_pfs,
    )

    print(f"\n=== Block D gate D->E: {gate_d.status.value} — {gate_d.reason} ===")
    for w in gate_d.warnings:
        print(f"  warn: {w}")

    from schemas.common import VerifiedSource
    by_source: dict[str, int] = {}
    for t in block_d.triplets:
        by_source[t.verified_source.value] = by_source.get(t.verified_source.value, 0) + 1
    print(f"\nТриплетов: {len(block_d.triplets)} | по Verified_Source: {by_source}")
    print(f"Unverified: {len(block_d.unverified_triplets)}")
    for t in block_d.unverified_triplets[:20]:
        print(f"  - №{t.index} [{t.heading_path}] {t.subject} -{t.predicate}-> {t.object}")

    out_path = _CHECKPOINT_DIR / "block_d.json"
    out_path.write_text(block_d.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nСохранено: {out_path} (гейт: {gate_d.status.value})")


if __name__ == "__main__":
    main()
