"""
Быстрый локальный аудит block_c.json (BetCity) без полного прогона Block D/E:
- citation groups (A.3) с min_required>0 — реально ли достигнуты;
- вершины A.7 — сколько literal-missing;
- snippet score по каждому пассажу (что уже есть в самом артефакте);
- счётчик [TODO: нужен реальный источник].

Запуск: cd "AI agent content" && python3 projects/bk_betcity_mobilnoe_prilozhenie/audit_text.py
"""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "agents" / "block_c"))

import counters as counters_mod  # noqa: E402
from schemas import block_a as A  # noqa: E402
from schemas import block_c as C  # noqa: E402

_PROJECT_DIR = Path(__file__).resolve().parent
_CHECKPOINT_DIR = _PROJECT_DIR / "checkpoints"


def main() -> None:
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))
    block_c = C.BlockCArtifact.model_validate_json((_CHECKPOINT_DIR / "block_c.json").read_text(encoding="utf-8"))

    full_text = "\n".join(
        [block_c.title, block_c.h1, block_c.meta_description, block_c.lead.text]
        + [p.text for p in block_c.passages]
        + [q.answer for q in block_c.faq.questions]
        + [b.text for b in block_c.baseline_sections]
    )

    print("=== Citation groups (A.3) ===")
    rows = (block_a.a3_citation_groups.data.get("top_bigrams", []) + block_a.a3_citation_groups.data.get("top_trigrams", []))
    unsatisfied = []
    for r in rows:
        min_req = counters_mod.min_required_occurrences(r["impr_sum"])
        found = counters_mod.count_citation_occurrences(full_text, r["phrase"])
        flag = "OK" if found >= min_req else ("FAIL" if min_req > 0 else "ok(0-req)")
        if min_req > 0:
            print(f"  [{flag}] {r['phrase']!r} impr={r['impr_sum']} need>={min_req} found={found}")
            if found < min_req:
                unsatisfied.append(r["phrase"])
    print(f"\nUnsatisfied (min_required>0): {unsatisfied}")

    print("\n=== Vertices (A.7) ===")
    vertices = block_a.a7_vertices.data.get("vertices", [])
    primary_text = "\n".join([block_c.title, block_c.h1, block_c.lead.text])
    total_impr = sum(v.get("impr_sum", 0) for v in vertices)
    missing_impr = 0
    for v in vertices:
        vertex = v["vertex"]
        in_primary = vertex.lower() in primary_text.lower()
        in_alt = vertex.lower() in full_text.lower()
        status = "OK_PRIMARY" if in_primary else ("OK_ALT" if in_alt else "MISSING")
        if status == "MISSING":
            missing_impr += v.get("impr_sum", 0)
        print(f"  [{status}] {vertex!r} impr_sum={v.get('impr_sum')}")
    missing_pct = round(100 * missing_impr / total_impr, 2) if total_impr else 0.0
    print(f"\nMissing impr%: {missing_pct} (blocks publication if >=5%)")

    print("\n=== Snippet Sentence Score (норма >=0.9) ===")
    fails = []
    for p in block_c.passages:
        score = p.audit.snippet_sentence_score.score
        if score < 0.9:
            fails.append((p.h2_ref, score))
    for h, s in fails:
        print(f"  [FAIL] {s:.3f}  {h}")
    print(f"Passed: {len(block_c.passages) - len(fails)}/{len(block_c.passages)}")

    todo_count = full_text.count("[TODO")
    print(f"\n[TODO: нужен реальный источник] упоминаний: {todo_count}")
    total_chars = sum(len(p.text) for p in block_c.passages) + len(block_c.lead.text) + \
        sum(len(q.answer) for q in block_c.faq.questions) + sum(len(b.text) for b in block_c.baseline_sections)
    print(f"Объём текста (без title/H1/meta): {total_chars} символов")


if __name__ == "__main__":
    main()
