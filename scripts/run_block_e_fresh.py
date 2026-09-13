"""
Довершает "свежий" прогон /bk/betboom/promokod/ (см. run_betboom_fresh.py / audit_fresh_text.py)
после того, как Block C и Block D уже прошли гейты на реальном тексте субагента:
берёт готовые чекпоинты block_a/b/c/d, прогоняет Block E (реальный HeadlessConsensusCheckClient,
не заглушка) и сохраняет финальные артефакты + рендер страницы + docx в projects/.

Запуск: cd "AI agent content" && python3 scripts/run_block_e_fresh.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_e.consensus_check_agent import HeadlessConsensusCheckClient
from agents.block_e import pipeline as block_e_pipeline

from integrations.docx_export import save_block_c_docx

from schemas import block_a as A
from schemas import block_b as B
from schemas import block_c as C
from schemas import block_d as D

_CHECKPOINT_DIR = _ROOT / "scripts" / "_betboom_fresh_checkpoints"
PAGE_SLUG = "/bk/betboom/promokod/"


def render_page_text(block_c: "C.BlockCArtifact") -> str:
    lines = [
        f"TITLE: {block_c.title}", f"META: {block_c.meta_description}", f"H1: {block_c.h1}", "",
        f"LEAD: {block_c.lead.text}", "",
    ]
    for p in block_c.passages:
        lines += [f"## {p.h2_ref}", p.text, ""]
        matching_tables = [t for t in block_c.tables if t.heading == p.h2_ref and t.rows]
        for t in matching_tables:
            lines.append(f"[ТАБЛИЦА: {t.table_type.value}, {t.row_count}x{t.col_count}]")
            for row in t.rows:
                lines.append(" | ".join(c.text for c in row.cells))
            lines.append("")
    for section in block_c.baseline_sections:
        lines += [f"## {section.section_type}", section.text, ""]
    lines.append("## FAQ")
    for q in block_c.faq.questions:
        lines += [f"В: {q.question}", f"О: {q.answer}", ""]
    return "\n".join(lines)


def main() -> None:
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))
    block_b = B.BlockBArtifact.model_validate_json((_CHECKPOINT_DIR / "block_b.json").read_text(encoding="utf-8"))
    block_c = C.BlockCArtifact.model_validate_json((_CHECKPOINT_DIR / "block_c_from_subagent.json").read_text(encoding="utf-8"))
    block_d = D.BlockDArtifact.model_validate_json((_CHECKPOINT_DIR / "block_d_from_subagent.json").read_text(encoding="utf-8"))

    print("=== Block E: реальный consensus_check (headless) + агрегатор + гейт E->publish ===", flush=True)
    consensus_client = HeadlessConsensusCheckClient()
    block_e, gate_e = block_e_pipeline.run_block_e(
        page_slug=PAGE_SLUG, block_a=block_a, block_b=block_b, block_c=block_c, block_d=block_d,
        consensus_client=consensus_client, revision=4,
    )

    checklist_passed = sum(1 for i in block_e.final_checklist if i.passed is True)
    checklist_failed = sum(1 for i in block_e.final_checklist if i.passed is False)
    print(f"\nГейт E->publish: {gate_e.status.value} — {gate_e.reason}")
    print(f"Публикационный статус: {block_e.publication_status.value}")
    print(f"Финальный чек-лист: passed={checklist_passed} failed={checklist_failed}")
    if checklist_failed:
        print("Не пройдено:")
        for item in block_e.final_checklist:
            if item.passed is False:
                print(f"  - [{item.category}] {item.description}: {item.notes}")
    l5 = next((l for l in block_e.score_audit.layers if l.layer.value == "L5"), None)
    if l5:
        print(f"Score L5: {l5.score_pct}%")
    print(f"Vertex audit: {len(block_e.vertex_audit.rows)} строк, missing_impr_pct={block_e.vertex_audit.missing_impr_pct}")
    if block_e.consensus_check.rows:
        print("\nConsensus check:")
        for row in block_e.consensus_check.rows:
            print(f"  - {row.fact!r}: verdict={row.verdict.value} risk={row.risk_level.value} action={row.action!r}")
    if block_e.human_gate and block_e.human_gate.blocking_fact_refs:
        print("\nHuman Gate — требуют ручной верификации:")
        for f in block_e.human_gate.blocking_fact_refs:
            print(f"  - {f}")

    output_dir = _ROOT / "projects" / (PAGE_SLUG.strip("/").replace("/", "_") + "_v4")
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, artifact in [("block_a", block_a), ("block_b", block_b), ("block_c", block_c), ("block_d", block_d), ("block_e", block_e)]:
        (output_dir / f"{name}.json").write_text(artifact.model_dump_json(indent=2), encoding="utf-8")
    (output_dir / "rendered_page.txt").write_text(render_page_text(block_c), encoding="utf-8")
    save_block_c_docx(block_c, output_dir / "BlockC.docx")
    print(f"\nАртефакты сохранены в: {output_dir}")


if __name__ == "__main__":
    main()
