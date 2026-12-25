"""
Ручной прогон Block D (триплеты + hallucination audit) и Block E (валидаторы +
consensus) поверх вручную отредактированного Block C (консолидация H2 про
бонусы по запросу оператора 2026-10-01) — StateMachine эскалировал на Block C
(editor[major], --max-retries 0), оператор правил текст сам вне state_machine,
поэтому продолжаем тем же "историческим путём", что scripts/run_end_to_end_*.py:
вызываем agents/block_d и agents/block_e напрямую, гоняем orchestrator/gates.py
по-настоящему (не подделываем результат).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "agents"))  # agents/block_d/pipeline.py делает `from block_c import ...`

from schemas import block_a as A
from schemas import block_b as B
from schemas import block_c as C
from schemas.common import GateStatus

from orchestrator import gates as gates_mod

from agents.block_d import pipeline as block_d_pipeline
from agents.block_d import triplet_generator_agent as TGA

from agents.block_e import pipeline as block_e_pipeline
from agents.block_e import consensus_check_agent as CCH

PROJECT = Path(__file__).resolve().parent
CKPT = PROJECT / "checkpoints" / "state_machine" / "bonus__sets__bonus-bk-leon"
PAGE_SLUG = "/bonus/sets/bonus-bk-leon/"

block_a = A.BlockAArtifact.model_validate(json.load(open(CKPT / "A" / "rev_1.json")))
block_b = B.BlockBArtifact.model_validate(json.load(open(CKPT / "B" / "rev_1.json")))
block_c = C.BlockCArtifact.model_validate(json.load(open(CKPT / "C" / "rev_2_manual_edit.json")))

print("=== Block D: триплеты + hallucination audit ===")
block_d, d_warnings = block_d_pipeline.build_block_d_artifact(
    page_slug=PAGE_SLUG,
    block_a=block_a,
    block_c=block_c,
    triplet_generator=TGA.HeadlessTripletGeneratorClient(),
)
for w in d_warnings:
    print("[Block D warning]", w)

d_gate = gates_mod.gate_d_to_e(block_d)
print(f"gate D->E: status={d_gate.status} reason={d_gate.reason}")

out_d = CKPT / "D"
out_d.mkdir(parents=True, exist_ok=True)
(out_d / "rev_1_manual.json").write_text(
    json.dumps(block_d.model_dump(mode="json"), ensure_ascii=False, indent=2), encoding="utf-8"
)
print(f"[write] {out_d / 'rev_1_manual.json'}")

if d_gate.status != GateStatus.PASSED:
    print("\nBlock D НЕ прошёл гейт — Block E не запускаю (честно останавливаюсь).")
    sys.exit(1)

print("\n=== Block E: валидаторы + consensus ===")
block_e, e_gate = block_e_pipeline.run_block_e(
    page_slug=PAGE_SLUG,
    block_a=block_a,
    block_b=block_b,
    block_c=block_c,
    block_d=block_d,
    consensus_client=CCH.HeadlessConsensusCheckClient(),
)
print(f"gate E->publish: status={e_gate.status} reason={e_gate.reason}")
print(f"publication_status={block_e.publication_status}")

out_e = CKPT / "E"
out_e.mkdir(parents=True, exist_ok=True)
(out_e / "rev_1_manual.json").write_text(
    json.dumps(block_e.model_dump(mode="json"), ensure_ascii=False, indent=2), encoding="utf-8"
)
print(f"[write] {out_e / 'rev_1_manual.json'}")

if e_gate.status == GateStatus.BLOCKED_HUMAN_REVIEW:
    print("\nBlock E заблокирован на Human Gate — высокорисковые факты без консенсуса:")
    for f in block_e.blocking_consensus_facts:
        print(" -", f.fact)
