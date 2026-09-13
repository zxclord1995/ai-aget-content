"""
Собирает финальный человекочитаемый текст (final/text_v1.md) из block_b.json +
block_c.json — тот же формат, что projects/bk_winline_promokod/text_v1.md и
projects/legalbet_uk_min_deposit_casino/text_v1.md: # H1, затем ## H2 (### для
H3 и для FAQ-вопросов) в порядке Skeleton, без служебных строк TITLE/META
(они остаются в block_c.json, доступны отдельно).

Запуск: cd "AI agent content" && python3 projects/bk_betcity_mobilnoe_prilozhenie/render_text_v1.py
"""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from schemas import block_b as B
from schemas import block_c as C

_PROJECT_DIR = Path(__file__).resolve().parent
_CHECKPOINT_DIR = _PROJECT_DIR / "checkpoints"
_FINAL_DIR = _PROJECT_DIR / "final"


def main() -> None:
    block_b = B.BlockBArtifact.model_validate_json((_CHECKPOINT_DIR / "block_b.json").read_text(encoding="utf-8"))
    block_c = C.BlockCArtifact.model_validate_json((_CHECKPOINT_DIR / "block_c.json").read_text(encoding="utf-8"))

    passage_by_heading = {p.h2_ref: p for p in block_c.passages}
    tables_by_heading: dict[str, list[C.TableBlock]] = {}
    for t in block_c.tables:
        if t.heading:
            tables_by_heading.setdefault(t.heading, []).append(t)

    def render_table(t: "C.TableBlock") -> list[str]:
        lines = []
        for i, row in enumerate(t.rows):
            lines.append("| " + " | ".join(c.text for c in row.cells) + " |")
            if i == 0:
                lines.append("|" + "|".join([" --- "] * len(row.cells)) + "|")
        lines.append("")
        return lines

    lines: list[str] = [f"# {block_c.h1}", ""]
    lines += [block_c.lead.text, ""]

    for row in block_b.skeleton:
        if row.role != B.SkeletonSectionRole.CONTENT:
            continue
        marker = "##" if row.level == B.HeadingLevel.H2 else "###"
        p = passage_by_heading.get(row.heading)
        if p is None:
            continue
        lines += [f"{marker} {row.heading}", "", p.text, ""]
        for t in tables_by_heading.get(row.heading, []):
            lines += render_table(t)

    lines += ["## FAQ", ""]
    for q in block_c.faq.questions:
        lines += [f"### {q.question}", "", q.answer, ""]

    baseline_order = ["Методология проверки", "Ответственная игра / Дисклеймер", "Источники"]
    display_heading = {
        "Методология проверки": "Методология проверки приложения BetCity",
        "Ответственная игра / Дисклеймер": "Ответственная игра",
        "Источники": "Источники",
    }
    by_section_type = {b.section_type: b for b in block_c.baseline_sections}
    for section_type in baseline_order:
        b = by_section_type.get(section_type)
        if b is None:
            continue
        lines += [f"## {display_heading[section_type]}", "", b.text, ""]

    _FINAL_DIR.mkdir(exist_ok=True)
    out_path = _FINAL_DIR / "text_v1.md"
    out_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"Сохранено: {out_path}")
    print(f"Объём (символы, весь файл): {len(out_path.read_text(encoding='utf-8'))}")
    print(f"[TODO] упоминаний: {out_path.read_text(encoding='utf-8').count('[TODO')}")


if __name__ == "__main__":
    main()
