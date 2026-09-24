#!/usr/bin/env python3
"""
audit_block_c.py — независимо от того, КАК появился текст Block C (реальная
генерация через scripts/run_pipeline.py или ручная точечная правка оператором
прямо в checkpoint-JSON), прогоняет его через ТЕ ЖЕ правила, что и обычный
прогон: passage_auditor (2.13/2.14/2.15/2.9/... — naturalness), editor_agent
(структура/дубли/противоречия всей статьи) и redundancy_mod (код-чек кросс-
пассажных повторов) — затем пересчитанный gate_c_to_d.

Появилось 2026-09-21 по прямому запросу оператора после того, как ручная
точечная правка (в обход всего пайплайна) сама внесла нарушение 2.13 —
"Они [ручные правки] должны проверяться правилами в будущем". Раньше
единственный способ узнать, прошла бы ручная правка гейт C->D, был перезапуск
всего Block C (дорого, LLM-вызовы на пассажи, которые никто не трогал) —
этот скрипт делает ТОЛЬКО audit/editor проход (2 группы LLM-вызовов, не 15-20
как у write_passage) и обновляет block_c.json на месте, чтобы дальнейший
resume пайплайна (scripts/run_pipeline.py) видел свежие audit/editor_review,
а не устаревшие с момента последней реальной генерации.

Пример:
  python3 scripts/audit_block_c.py \\
    --artifact projects/my_project/checkpoints/state_machine/.../C/rev_1.json \\
    --update-in-place
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from schemas import block_c as C

from agents.block_c import passage_auditor_agent as passage_auditor_agent_mod
from agents.block_c import editor_agent as editor_agent_mod
from agents.block_c import redundancy as redundancy_mod

from orchestrator import gates as gates_mod


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--artifact", required=True, type=Path, help="Путь к block_c checkpoint JSON (C/rev_N.json)")
    p.add_argument(
        "--update-in-place", action="store_true",
        help="Записать пересчитанные audit/editor_review обратно в --artifact (иначе только печатает отчёт)",
    )
    return p.parse_args()


def main() -> int:
    args = _parse_args()
    raw = json.loads(args.artifact.read_text(encoding="utf-8"))
    artifact = C.BlockCArtifact.model_validate(raw)

    rules_audit = passage_auditor_agent_mod.load_rules_slice()
    auditor = passage_auditor_agent_mod.HeadlessPassageAuditorClient()
    editor = editor_agent_mod.HeadlessEditorClient()

    # Тот же порядок/маркировка audit_targets, что build_block_c_artifact
    # (agents/block_c/pipeline.py) — чтобы наши labels совпадали 1-в-1 с тем,
    # что видит обычный прогон, и находки были сравнимы между собой.
    labels = ["lead"] + [f"content::{p.h2_ref}" for p in artifact.passages] + [
        f"faq::{q.question}" for q in artifact.faq.questions
    ]
    texts = [artifact.lead.text] + [p.text for p in artifact.passages] + [
        q.answer for q in artifact.faq.questions
    ]
    print(f"Аудит {len(texts)} текстов ({len(artifact.passages)} пассажей + lead + {len(artifact.faq.questions)} FAQ)...")
    results = auditor.audit_passages(passages=texts, rules=rules_audit)
    results_by_label = dict(zip(labels, results))

    naturalness_problems: list[str] = []
    new_passages = []
    for p in artifact.passages:
        semantic = results_by_label.get(f"content::{p.h2_ref}")
        # naturalness_ok=False - единственный надёжный сигнал реального нарушения
        # (см. agents/block_c/pipeline.py: issues пишутся в артефакт ТОЛЬКО вместе
        # с ним — иначе объясняющая фраза "императив допустим, нарушения нет"
        # ложно триггерит gate_c_to_d, реальный кейс 2026-09-21).
        issues = semantic.naturalness_issues if semantic and not semantic.naturalness_ok else []
        if issues:
            naturalness_problems.append(f"{p.h2_ref}: {issues}")
        new_audit = p.audit.model_copy(update={"naturalness_issues": issues})
        new_passages.append(p.model_copy(update={"audit": new_audit}))
    artifact = artifact.model_copy(update={"passages": new_passages})

    lead_semantic = results_by_label.get("lead")
    if lead_semantic and not lead_semantic.naturalness_ok:
        naturalness_problems.append(f"LEAD: {lead_semantic.naturalness_issues}")

    for q in artifact.faq.questions:
        semantic = results_by_label.get(f"faq::{q.question}")
        if semantic and not semantic.naturalness_ok:
            naturalness_problems.append(f"FAQ {q.question!r}: {semantic.naturalness_issues}")

    # Кросс-пассажное дублирование (код-чек, без LLM) — тот же вызов, что в
    # build_block_c_artifact.
    redundancy = redundancy_mod.build_from_block_c(artifact)
    redundancy_lines = []
    for pair in redundancy.redundant_pairs:
        tag = "сильно дублируют друг друга" if pair.strong else "пересекаются тезисами"
        redundancy_lines.append(f"«{pair.label_a}» и «{pair.label_b}» {tag} (containment {pair.containment:.0%})")
    for dup in redundancy.duplicate_sentences:
        redundancy_lines.append(f"предложение повторяется дословно в {dup.labels}: «{dup.sentence[:80]}…»")

    # Финальный проход "главреда" по собранной статье целиком — тот же формат
    # article_text, что строит build_block_c_artifact.
    article_lines = [f"TITLE: {artifact.title}", f"H1: {artifact.h1}", "", f"LEAD: {artifact.lead.text}", ""]
    for p in artifact.passages:
        article_lines += [f"## {p.h2_ref}", p.text, ""]
    for q in artifact.faq.questions:
        article_lines += [f"### FAQ: {q.question}", q.answer, ""]
    for b in artifact.baseline_sections:
        article_lines += [f"## {b.section_type}", b.text, ""]
    print("Финальный проход editor_agent по всей статье...")
    report = editor.review_article(article_text="\n".join(article_lines), rules=rules_audit)
    artifact = artifact.model_copy(update={
        "editor_review": C.EditorReviewSummary(severity=report.severity, overall_assessment=report.overall_assessment)
    })

    print("\n=== Naturalness (2.9/2.12/2.13/2.14/2.15/...) — реальные нарушения ===")
    if naturalness_problems:
        for line in naturalness_problems:
            print(f"  - {line}")
    else:
        print("  чисто")

    print("\n=== Redundancy (код-чек) ===")
    if redundancy_lines:
        for line in redundancy_lines:
            print(f"  - {line}")
    else:
        print("  чисто")

    print(f"\n=== editor_agent: severity={report.severity} ===")
    print(f"  {report.overall_assessment}")
    for issue in report.structural_issues:
        print(f"  structure: {issue}")
    for rt in report.redundant_theses:
        print(f"  redundancy: «{rt.thesis}» -> {rt.sections}")
    for glitch in report.glitches:
        print(f"  glitch: {glitch}")

    gate_result = gates_mod.gate_c_to_d(artifact)
    print(f"\n=== gate_c_to_d: {gate_result.status.value} ===")
    print(f"  {gate_result.reason}")
    for w in gate_result.warnings:
        print(f"  warning: {w}")

    if args.update_in_place:
        args.artifact.write_text(
            json.dumps(artifact.model_dump(mode="json"), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"\nОбновлено на месте: {args.artifact}")

    return 0 if gate_result.status.value == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
