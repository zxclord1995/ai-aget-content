"""
docx_export.py — человекочитаемый экспорт готового текста страницы в Word
(ТЗ раздел 2.3, таблица артефактов: "C | block_c.json | Экспорт для человека:
BlockC.docx + BlockC.xlsx"). BlockC.xlsx (таблица аудита 7 критериев на пассаж)
не реализован на этом проходе — здесь только текстовый .docx для ревью/копирайтера.

Экспортируется ТОЛЬКО текст, готовый к публикации (H1/lead/H2-пассажи/
baseline-секции/FAQ) — не JSON-метаданные аудита (word_count, snippet_score и т.п.),
те остаются в block_c.json для машинной проверки. Title/meta description (SEO-теги,
не читательский текст) в документ не идут — этот .docx для чтения/вычитки, а не
CMS-полей.

Формат — плоский (2026-09-22, по прямому запросу оператора: "формат который лежит
в папке final намного лучше"; референс — final/promokody_bukmekerov_na_vychitku.docx,
собранный вручную оператором): везде стиль Word "Normal", иерархия только через
размер шрифта (H1 20pt bold, H2 16pt, вопрос FAQ 14pt, тело/списки 12pt, таблицы
10pt) — без стилей Heading N/List Bullet/List Number (Word-навигация по ним не нужна
для вычитки) и без **жирного** внутри текста (markdown-разметка модели схлопывается
в обычный текст, не в форматирование). Списки — литеральные "• "/"N. " в теле
абзаца. Таблицы остаются настоящими таблицами Word (стиль Table Grid) — их читать
построчно неудобно, в отличие от списков/подзаголовков.

Модель-писатель, несмотря на инструкции, иногда возвращает в text остаточный
markdown (**жирный**, ## подзаголовки, > цитаты, | pipe | таблицы) — здесь это
распознаётся и раскладывается на абзацы/списки/pipe-таблицы, но без превращения
в Word-стили forматирования (см. выше).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from docx import Document
from docx.shared import Pt

from schemas import block_b as B
from schemas import block_c as C

_BULLET_LINE_RE = re.compile(r"^\s*[-*+]\s+(.*)$")
_NUMBERED_LINE_RE = re.compile(r"^\s*(\d+[.)]\s+.*)$")
_HEADING_RE = re.compile(r"^\s*#{1,6}\s+(.*?)\s*#*\s*$")
_QUOTE_RE = re.compile(r"^\s*>\s?(.*)$")
_HR_RE = re.compile(r"^\s*([-*_])(?:\s*\1){2,}\s*$")
_PIPE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")
_PIPE_SEP_RE = re.compile(r"^[\s:|-]+$")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")

_BASELINE_TYPE_VALUES = {t.value for t in B.BaselineSectionType}
_DOC_FONT = "Aptos"
_TITLE_SIZE = Pt(20)
_H2_SIZE = Pt(16)
_H3_SIZE = Pt(14)
_BODY_SIZE = Pt(12)
_TABLE_SIZE = Pt(10)


def _strip_markdown(text: str) -> str:
    """Плоский текст без markdown-разметки — везде здесь, разметка не превращается в форматирование."""
    text = _LINK_RE.sub(r"\1 (\2)", text)
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), text)
    text = re.sub(r"(?<!\*)\*(?!\s)([^*\n]+?)(?<!\s)\*(?!\*)|_(?!\s)([^_\n]+?)(?<!\s)_",
                  lambda m: m.group(1) or m.group(2), text)
    text = text.replace("`", "")
    return text.strip()


def _set_default_font(doc: "Document") -> None:
    style = doc.styles["Normal"]
    style.font.name = _DOC_FONT
    style.font.size = _BODY_SIZE


def _add_flat_paragraph(doc: "Document", text: str, *, size: Pt = _BODY_SIZE, bold: bool = False):
    p = doc.add_paragraph()
    run = p.add_run(_strip_markdown(text))
    run.bold = bold
    run.font.size = size
    run.font.name = _DOC_FONT
    return p


def _split_pipe_row(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _add_pipe_table(doc: "Document", lines: list[str]) -> None:
    rows: list[list[str]] = []
    for ln in lines:
        body = ln.strip().strip("|")
        if _PIPE_SEP_RE.match(body):  # строка-разделитель |---|:--:|
            continue
        cells = _split_pipe_row(ln)
        if any(c for c in cells):
            rows.append(cells)
    if not rows:
        return
    cols = max(len(r) for r in rows)
    table = doc.add_table(rows=len(rows), cols=cols)
    table.style = "Table Grid"
    for r_idx, row in enumerate(rows):
        for c_idx in range(cols):
            cell = table.rows[r_idx].cells[c_idx]
            cell.text = ""
            run = cell.paragraphs[0].add_run(_strip_markdown(row[c_idx] if c_idx < len(row) else ""))
            run.font.size = _TABLE_SIZE
            run.font.name = _DOC_FONT
            run.bold = r_idx == 0


def _add_markdown_text(doc: "Document", text: str) -> None:
    """text -> плоские абзацы / литеральные списки / pipe-таблицы, без Word-стилей форматирования."""
    lines = (text or "").splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue

        if _PIPE_ROW_RE.match(line):
            block = []
            while i < len(lines) and _PIPE_ROW_RE.match(lines[i]):
                block.append(lines[i])
                i += 1
            _add_pipe_table(doc, block)
            continue

        heading_match = _HEADING_RE.match(line)
        quote_match = _QUOTE_RE.match(line)
        bullet_match = _BULLET_LINE_RE.match(line)
        numbered_match = _NUMBERED_LINE_RE.match(line)

        if _HR_RE.match(line):
            pass
        elif heading_match:
            # ## внутри пассажа — редкий остаточный markdown модели, не должен
            # перебивать H2 самого пассажа: печатаем чуть крупнее тела, не как H2.
            _add_flat_paragraph(doc, heading_match.group(1), size=_H3_SIZE)
        elif quote_match:
            _add_flat_paragraph(doc, quote_match.group(1))
        elif bullet_match:
            _add_flat_paragraph(doc, f"• {bullet_match.group(1)}")
        elif numbered_match:
            _add_flat_paragraph(doc, numbered_match.group(1))
        else:
            _add_flat_paragraph(doc, line)
        i += 1


def _add_table_block(doc: "Document", table: "C.TableBlock", *, print_heading: bool = True) -> None:
    if not table.rows:
        note = doc.add_paragraph()
        run = note.add_run(f"[Таблица: {table.table_type.value}, {table.row_count}×{table.col_count}]")
        run.italic = True
        run.font.size = _BODY_SIZE
        run.font.name = _DOC_FONT
        return

    if table.heading and print_heading:
        _add_flat_heading(doc, table.heading, size=_H3_SIZE)
    cols = max(table.col_count, max((len(r.cells) for r in table.rows), default=table.col_count), 1)
    docx_table = doc.add_table(rows=len(table.rows), cols=cols)
    docx_table.style = "Table Grid"
    for row_idx, row in enumerate(table.rows):
        for col_idx, cell in enumerate(row.cells):
            if col_idx >= cols:
                break
            docx_cell = docx_table.rows[row_idx].cells[col_idx]
            docx_cell.text = ""
            run = docx_cell.paragraphs[0].add_run(_strip_markdown(cell.text))
            run.font.size = _TABLE_SIZE
            run.font.name = _DOC_FONT
            run.bold = cell.is_header


def _add_flat_heading(doc: "Document", text: str, *, size: Pt = _H2_SIZE):
    return _add_flat_paragraph(doc, text, size=size, bold=False)


def build_block_c_docx(block_c: "C.BlockCArtifact") -> "Document":
    doc = Document()
    _set_default_font(doc)

    _add_flat_paragraph(doc, block_c.h1, size=_TITLE_SIZE, bold=True)
    _add_flat_paragraph(doc, block_c.lead.text or "")

    tables_by_heading: dict[str, list["C.TableBlock"]] = {}
    unmatched_tables: list["C.TableBlock"] = []
    passage_headings = {p.h2_ref for p in block_c.passages}
    # 2026-09-26: структурные роли (Сравнение/Плюсы-минусы/Сценарии выбора) — это
    # baseline_sections с section_type==текст заголовка, не block_c.passages (см.
    # agents/block_c/pipeline.py) — раньше их таблицы не матчились сюда и уходили в
    # unmatched_tables, печатаясь оторванно от своего текста.
    structural_headings = {
        s.section_type for s in block_c.baseline_sections if s.section_type not in _BASELINE_TYPE_VALUES
    }
    known_headings = passage_headings | structural_headings
    for table in block_c.tables:
        if table.heading and table.heading in known_headings:
            tables_by_heading.setdefault(table.heading, []).append(table)
        else:
            unmatched_tables.append(table)

    for passage in block_c.passages:
        _add_flat_heading(doc, passage.h2_ref)
        _add_markdown_text(doc, passage.text)
        for table in tables_by_heading.get(passage.h2_ref, []):
            _add_table_block(doc, table, print_heading=False)

    for table in unmatched_tables:
        _add_table_block(doc, table)

    # Секции структурных ролей (Сравнение продуктов / Плюсы-минусы / Сценарии
    # выбора и т.п.) — это контентные H2, а не служебные baseline-секции: печатаем
    # их СРАЗУ после пассажей, а не после Методологии / Источников (иначе структура
    # документа читается вывернутой).
    structural_sections = [s for s in block_c.baseline_sections if s.section_type not in _BASELINE_TYPE_VALUES]
    true_baseline_sections = [s for s in block_c.baseline_sections if s.section_type in _BASELINE_TYPE_VALUES]

    for section in structural_sections:
        _add_flat_heading(doc, section.section_type)
        _add_markdown_text(doc, section.text)
        for table in tables_by_heading.get(section.section_type, []):
            _add_table_block(doc, table, print_heading=False)

    if block_c.faq.questions:
        _add_flat_heading(doc, "Часто задаваемые вопросы")
        for q in block_c.faq.questions:
            _add_flat_paragraph(doc, q.question, size=_H3_SIZE)
            _add_markdown_text(doc, q.answer)

    for section in true_baseline_sections:
        _add_flat_heading(doc, section.section_type)
        _add_markdown_text(doc, section.text)

    return doc


def save_block_c_docx(block_c: "C.BlockCArtifact", path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    build_block_c_docx(block_c).save(str(path))
    return path
