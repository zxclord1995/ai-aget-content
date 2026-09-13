"""
Block E для /shkola-bettinga/mobilnoe-prilozhenie-bk-betcity-gde-skachat-i-kak-delat-stavki/
(BetCity, мобильное приложение) — агрегатор + гейт E->publish + human-gate hook
+ (сухой прогон, без реальной публикации в CMS) run_publication.

consensus_client = HeadlessConsensusCheckClient() (реальный клиент), но
aggregator.py вызывает его только `if key_facts:` — а key_facts строится из
a5_pfs (недоступен у BetCity, см. run_block_a.py), поэтому реального вызова
здесь физически не будет: это не баг, просто на этом проекте нет ключевых
PFS-фактов, которые нужно было бы сверять на консенсус с конкурентами.

Запуск: cd "AI agent content" && python3 projects/bk_betcity_mobilnoe_prilozhenie/run_block_e.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_e import consensus_check_agent as CCA
from agents.block_e import pipeline as block_e_pipeline

from integrations.cms_publish_client import InMemoryCmsPublishClient
from integrations.docx_export import save_block_c_docx
from integrations.publication_journal import InMemoryPublicationJournal
from integrations.publish_pipeline import run_publication

from human_review.queue import InMemoryHumanReviewQueue

from schemas import block_a as A
from schemas import block_b as B
from schemas import block_c as C
from schemas import block_d as D
from orchestrator.gates import gate_e_to_publish

_PROJECT_DIR = Path(__file__).resolve().parent
_CHECKPOINT_DIR = _PROJECT_DIR / "checkpoints"
_FINAL_DIR = _PROJECT_DIR / "final"
PAGE_SLUG = "/shkola-bettinga/mobilnoe-prilozhenie-bk-betcity-gde-skachat-i-kak-delat-stavki/"


def main() -> None:
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))
    block_b = B.BlockBArtifact.model_validate_json((_CHECKPOINT_DIR / "block_b.json").read_text(encoding="utf-8"))
    block_c = C.BlockCArtifact.model_validate_json((_CHECKPOINT_DIR / "block_c.json").read_text(encoding="utf-8"))
    block_d = D.BlockDArtifact.model_validate_json((_CHECKPOINT_DIR / "block_d.json").read_text(encoding="utf-8"))

    print("=== Block E (BetCity): aggregator + gate E->publish ===", flush=True)

    consensus_client = CCA.HeadlessConsensusCheckClient()
    block_e, gate_e = block_e_pipeline.run_block_e(
        page_slug=PAGE_SLUG, block_a=block_a, block_b=block_b, block_c=block_c, block_d=block_d,
        consensus_client=consensus_client, revision=1,
    )

    print(f"\n=== Gate E->publish: {gate_e.status.value} — {gate_e.reason} ===")
    if gate_e.warnings:
        print("Предупреждения:")
        for w in gate_e.warnings:
            print(f"  - {w}")

    print(f"\npublication_status: {block_e.publication_status.value}")

    print("\n--- 4-в-1 Yandex check ---")
    print(f"citation_groups.all_closed: {block_e.four_in_one_yandex_check.citation_groups.all_closed}")
    print(f"bert_fields.all_4_fields_ok: {block_e.four_in_one_yandex_check.bert_fields.all_4_fields_ok}")

    print("\n--- Final checklist (BLOCKING только) ---")
    for item in block_e.final_checklist:
        if item.item_type.value == "blocking":
            flag = "OK" if item.passed else "FAIL"
            print(f"  [{flag}] {item.item_id}: {item.description} (notes={item.notes})")

    print("\n--- Final checklist (WARNING, только failed) ---")
    for item in block_e.final_checklist:
        if item.item_type.value == "warning" and item.passed is False:
            print(f"  [WARN-FAIL] {item.item_id}: {item.description} (notes={item.notes})")

    print(f"\nVertex audit: total_core_impr={block_e.vertex_audit.total_core_impr}, "
          f"missing_impr_pct={block_e.vertex_audit.missing_impr_pct}, "
          f"blocks_publication={block_e.vertex_audit.blocks_publication}")
    for row in block_e.vertex_audit.rows:
        print(f"  [{row.status.value}] {row.vertex!r} impr_sum={row.impr_sum} found_in={row.found_in}")

    l5 = next((l for l in block_e.score_audit.layers if l.layer.value == "L5"), None)
    print(f"\nScore L5: {l5}")

    out_path = _CHECKPOINT_DIR / "block_e.json"
    out_path.write_text(block_e.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nСохранено: {out_path} (гейт: {gate_e.status.value})")

    # --- Публикация (сухой прогон, без реальной CMS) ---
    cms_client = InMemoryCmsPublishClient()
    publication_journal = InMemoryPublicationJournal()
    review_queue = InMemoryHumanReviewQueue()
    block_e_final, outcome = run_publication(
        page_slug=PAGE_SLUG, revision=1, block_c=block_c, block_e=block_e, gate_result=gate_e,
        cms_client=cms_client, publication_journal=publication_journal, human_review_queue=review_queue,
    )
    print(f"\n=== Публикация (dry-run, InMemory) ===")
    print(f"outcome: {outcome.value}")
    print(f"publication_status (final): {block_e_final.publication_status.value}")
    print(f"CMS calls: {cms_client.publish_calls}")
    print(f"Pending human review: {[item.fact for item in review_queue.pending()]}")

    _FINAL_DIR.mkdir(exist_ok=True)
    for name, artifact in [("block_a", block_a), ("block_b", block_b), ("block_c", block_c),
                            ("block_d", block_d), ("block_e", block_e_final)]:
        (_FINAL_DIR / f"{name}.json").write_text(artifact.model_dump_json(indent=2), encoding="utf-8")
    save_block_c_docx(block_c, _FINAL_DIR / "BlockC.docx")
    (_CHECKPOINT_DIR / "block_e.json").write_text(block_e_final.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nФинальные артефакты сохранены в: {_FINAL_DIR}")


if __name__ == "__main__":
    main()
