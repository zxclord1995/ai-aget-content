"""
Block D для /shkola-bettinga/mobilnoe-prilozhenie-bk-betcity-gde-skachat-i-kak-delat-stavki/
(BetCity, мобильное приложение) — РЕАЛЬНАЯ генерация триплетов через headless
Claude (HeadlessTripletGeneratorClient), 1 вызов на каждый content-пассаж Block C.

ИЗВЕСТНОЕ ОГРАНИЧЕНИЕ гейта D->E (см. agents/block_d/hallucination_audit.py):
Verified_Source для ЛЮБОГО триплета, чей Object содержит цифру/дату (правило
3.11, needs_hallucination_check), может быть только OSL (совпадение с A.5 PFS)
или SERP-1-2/SERP-3+ (совпадение с телом страниц конкурентов, A.6 CSM) — оба
источника у BetCity недоступны (нет SERP-выгрузки с official-доменом, нет
сохранённых страниц конкурентов, см. run_block_a.py). Значит ЛЮБОЙ численный
факт в триплете, который триплет-экстрактор поднимет из текста (год "2026",
номер горячей линии ответственной игры и т.п.), механически получит
Verified_Source=UNVERIFIED и провалит гейт D->E (retry_step=16) — это
объективное следствие отсутствия PFS/CSM, а не баг генерации триплетов или
текста. Не патчится здесь и не патчится в orchestrator/gates.py — фиксируется
в финальном отчёте прогона как известное ограничение.

Запуск: cd "AI agent content" && python3 projects/bk_betcity_mobilnoe_prilozhenie/run_block_d.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_d import triplet_generator_agent as TGA
from agents.block_d import pipeline as block_d_pipeline

from schemas import block_a as A
from schemas import block_c as C

_PROJECT_DIR = Path(__file__).resolve().parent
_CHECKPOINT_DIR = _PROJECT_DIR / "checkpoints"
PAGE_SLUG = "/shkola-bettinga/mobilnoe-prilozhenie-bk-betcity-gde-skachat-i-kak-delat-stavki/"


class _LoggingTripletGeneratorClient:
    def __init__(self, inner: "TGA.TripletGeneratorClient") -> None:
        self._inner = inner

    def generate_triplets(self, *, heading: str, **kwargs):
        print(f"  [triplet_generator] {heading!r} ...", flush=True)
        return self._inner.generate_triplets(heading=heading, **kwargs)


def main() -> None:
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))
    block_c = C.BlockCArtifact.model_validate_json((_CHECKPOINT_DIR / "block_c.json").read_text(encoding="utf-8"))

    print("=== Block D (BetCity): РЕАЛЬНАЯ генерация триплетов через headless Claude ===", flush=True)
    print(f"Content-пассажей для экстракции триплетов: {len(block_c.passages)}", flush=True)

    triplet_generator = _LoggingTripletGeneratorClient(TGA.HeadlessTripletGeneratorClient())

    block_d, gate_d = block_d_pipeline.run_block_d(
        page_slug=PAGE_SLUG, block_a=block_a, block_c=block_c, triplet_generator=triplet_generator, revision=1,
    )

    print(f"\n=== Block D gate D->E: {gate_d.status.value} — {gate_d.reason} ===")
    if gate_d.warnings:
        print("Предупреждения:")
        for w in gate_d.warnings:
            print(f"  - {w}")

    print(f"\nТриплетов всего: {len(block_d.triplets)}")
    from schemas.common import VerifiedSource
    by_source: dict[str, int] = {}
    for t in block_d.triplets:
        by_source[t.verified_source.value] = by_source.get(t.verified_source.value, 0) + 1
    print(f"По Verified_Source: {by_source}")
    print(f"Unverified триплетов: {len(block_d.unverified_triplets)}")
    for t in block_d.unverified_triplets:
        print(f"  - №{t.index} [{t.heading_path}] {t.subject} -{t.predicate}-> {t.object} (type={t.triplet_type.value})")

    print(f"\nis_implicit: {block_d.page_roles.is_implicit}")
    print(f"is_reference_page: {block_d.page_roles.is_reference_page}")
    print(f"path_chains: {len(block_d.path_chains)}")
    print(f"high_ps_triplets_missing_channels: {len(block_d.high_ps_triplets_missing_channels)}")

    out_path = _CHECKPOINT_DIR / "block_d.json"
    out_path.write_text(block_d.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nСохранено: {out_path} (гейт: {gate_d.status.value})")


if __name__ == "__main__":
    main()
