"""Быстрая локальная проверка 4.1f (citation groups) без полного прогона Block D/E —
сама проверка чисто кодовая (agents/block_e/citation_groups.py), не LLM."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from schemas import block_a as A
from schemas import block_c as C
from agents.block_e import citation_groups as citation_groups_mod
from agents.block_e.aggregator import _full_page_text, _citation_rows_from_block_a

PROJECT = Path(__file__).resolve().parent
CKPT = PROJECT / "checkpoints" / "state_machine" / "bonus__sets__bonus-bk-leon"

c_path = sys.argv[1] if len(sys.argv) > 1 else str(CKPT / "C" / "rev_1_manual_edit.json")

block_a = A.BlockAArtifact.model_validate(json.load(open(CKPT / "A" / "rev_1.json")))
block_c = C.BlockCArtifact.model_validate(json.load(open(c_path)))

full_text = _full_page_text(block_c)
rows = _citation_rows_from_block_a(block_a)
audit = citation_groups_mod.build_citation_groups_audit(full_text, rows)

missing = [r for r in audit.rows if r.found_count < r.min_required]
ok = [r for r in audit.rows if r.found_count >= r.min_required]
print(f"OK: {len(ok)}/{len(audit.rows)}")
for r in missing:
    print(f"  MISSING need={r.min_required} have={r.found_count}  '{r.phrase}'")
if not missing:
    print("Все группы закрыты.")
