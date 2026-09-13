"""
Block B (v5) для /bk/betboom/promokod/: реальные build_content_skeleton +
build_outline (headless) поверх block_a.json v5, чей a11_gap_map уже переписан
ACCEPTED-находками semantic_gap_agent (см. gap_approval_decisions.py) —
skeleton_builder подхватит их через agents/block_b/pipeline.py:
_accepted_gap_h2_from_block_a (штатный механизм, без правок кода Block B).

Запуск: cd "AI agent content" && python3 scripts/run_betboom_v5_block_b.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_b import skeleton_builder_agent as SBA
from agents.block_b import outline_builder_agent as OBA
from agents.block_b import pipeline as block_b_pipeline

from schemas import block_a as A

_CHECKPOINT_DIR = _ROOT / "scripts" / "_betboom_v5_checkpoints"
PAGE_SLUG = "/bk/betboom/promokod/"


def main() -> None:
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))

    print("=== Block B v5: build_content_skeleton + build_outline (headless) ===", flush=True)
    skeleton_builder = SBA.HeadlessSkeletonBuilderClient()
    outline_builder = OBA.HeadlessOutlineBuilderClient()
    block_b, gate_b = block_b_pipeline.run_block_b(
        page_slug=PAGE_SLUG, block_a=block_a, skeleton_builder=skeleton_builder, outline_builder=outline_builder,
    )

    print(f"\nBlock B gate: {gate_b.status.value} — {gate_b.reason}")
    print(f"Skeleton rows: {len(block_b.skeleton)}")
    for row in block_b.skeleton:
        print(f"  - [{row.role.value}] {row.heading!r} axis={getattr(row, 'gsc_axis_ref', None)!r} formula={getattr(row, 'formula', None)}")
        if getattr(row, "content_brief", None):
            print(f"      brief: {row.content_brief!r}")
    print(f"\nFAQ outline: {len(block_b.faq_outline)} вопросов")
    for entry in block_b.faq_outline:
        print(f"  - {entry.question!r}")

    if gate_b.status.value != "passed":
        raise RuntimeError(f"Block B gate не прошёл: {gate_b.reason}")

    out_path = _CHECKPOINT_DIR / "block_b.json"
    out_path.write_text(block_b.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nСохранено: {out_path}")


if __name__ == "__main__":
    main()
