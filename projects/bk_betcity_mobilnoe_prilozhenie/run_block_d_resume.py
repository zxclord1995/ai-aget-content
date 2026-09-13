"""
Повторная сборка Block D после того, как реальный прогон run_block_d.py вернул
явный ДЕФЕКТ ГЕНЕРАЦИИ (не ограничение данных) для одного H2: triplet_generator
для 'Приложение бетсити VS мобильная версия сайта' вернул два триплета из
заглушечных значений ("test/test/test", "test2/test2/test2" — предикаты вне
контролируемого словаря 3.6, объект №38 закономерно UNVERIFIED). Это НЕ то же
самое, что честное ограничение "нет PFS/CSM для проверки цифр" (см. docstring
run_block_d.py) — это просто плохой ответ модели на конкретный вызов, поэтому
он ПЕРЕГЕНЕРИРУЕТСЯ реальным вызовом, а не патчится вручную.

Остальные 14 H2 — тот же самый результат, что и в предыдущем реальном прогоне
(MemoizedTripletGeneratorClient переиспользует уже сохранённые triplets из
checkpoints/block_d.json по heading_path, без повторных вызовов).

Запуск: cd "AI agent content" && python3 projects/bk_betcity_mobilnoe_prilozhenie/run_block_d_resume.py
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
from schemas import block_d as D

_PROJECT_DIR = Path(__file__).resolve().parent
_CHECKPOINT_DIR = _PROJECT_DIR / "checkpoints"
PAGE_SLUG = "/shkola-bettinga/mobilnoe-prilozhenie-bk-betcity-gde-skachat-i-kak-delat-stavki/"

_RETRY_HEADING = "Приложение бетсити VS мобильная версия сайта"


class MemoizedTripletGeneratorClient:
    def __init__(self, inner: "TGA.TripletGeneratorClient", prior_block_d: "D.BlockDArtifact") -> None:
        self._inner = inner
        self._cache: dict[str, TGA.TripletDraftBatch] = {}
        by_heading: dict[str, list] = {}
        for t in prior_block_d.triplets:
            by_heading.setdefault(t.heading_path, []).append(t)
        for heading, triplets in by_heading.items():
            if heading == _RETRY_HEADING:
                continue
            self._cache[heading] = TGA.TripletDraftBatch(triplets=[
                TGA.TripletDraft(
                    subject=t.subject, canonical_entity=t.canonical_entity, predicate=t.predicate,
                    object=t.object, triplet_type=t.triplet_type.value, ps=t.ps,
                    entity_confidence=t.entity_confidence, mention_confidence=t.mention_confidence,
                    sentiment_polarity=t.sentiment_polarity.value, ud_pattern=t.ud_pattern,
                    expected_case=t.expected_case.value if t.expected_case else None,
                    best_realization_form=t.best_realization_form, provenance_text_span=t.provenance_text_span,
                    is_compound=t.is_compound, compound_components=t.compound_components,
                )
                for t in triplets
            ])
        self.new_calls: list[str] = []

    def generate_triplets(self, *, heading: str, **kwargs) -> "TGA.TripletDraftBatch":
        if heading in self._cache:
            return self._cache[heading]
        self.new_calls.append(heading)
        print(f"  [triplet_generator:NEW] {heading!r} ...", flush=True)
        return self._inner.generate_triplets(heading=heading, **kwargs)


def main() -> None:
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))
    block_c = C.BlockCArtifact.model_validate_json((_CHECKPOINT_DIR / "block_c.json").read_text(encoding="utf-8"))
    prior_block_d = D.BlockDArtifact.model_validate_json((_CHECKPOINT_DIR / "block_d.json").read_text(encoding="utf-8"))

    triplet_generator = MemoizedTripletGeneratorClient(TGA.HeadlessTripletGeneratorClient(), prior_block_d)

    block_d, gate_d = block_d_pipeline.run_block_d(
        page_slug=PAGE_SLUG, block_a=block_a, block_c=block_c, triplet_generator=triplet_generator, revision=2,
    )

    print(f"\n=== Block D gate D->E: {gate_d.status.value} — {gate_d.reason} ===")
    if gate_d.warnings:
        print("Предупреждения:")
        for w in gate_d.warnings:
            print(f"  - {w}")

    print(f"\nНовых реальных вызовов triplet_generator: {triplet_generator.new_calls}")
    print(f"Триплетов всего: {len(block_d.triplets)}")
    by_source: dict[str, int] = {}
    for t in block_d.triplets:
        by_source[t.verified_source.value] = by_source.get(t.verified_source.value, 0) + 1
    print(f"По Verified_Source: {by_source}")
    print(f"Unverified триплетов: {len(block_d.unverified_triplets)}")
    for t in block_d.unverified_triplets:
        print(f"  - №{t.index} [{t.heading_path}] {t.subject} -{t.predicate}-> {t.object} (type={t.triplet_type.value})")

    print(f"\nis_implicit: {block_d.page_roles.is_implicit}")

    for t in block_d.triplets:
        if t.heading_path == _RETRY_HEADING:
            print(f"  №{t.index} {t.subject} -{t.predicate}-> {t.object} (verified={t.verified_source.value})")

    out_path = _CHECKPOINT_DIR / "block_d.json"
    out_path.write_text(block_d.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nСохранено: {out_path} (гейт: {gate_d.status.value})")


if __name__ == "__main__":
    main()
