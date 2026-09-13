"""
docx_export.py — человекочитаемый экспорт готового текста страницы в Word
(ТЗ раздел 2.3, таблица артефактов: "C | block_c.json | Экспорт для человека:
BlockC.docx + BlockC.xlsx"). BlockC.xlsx (таблица аудита 7 критериев на пассаж)
не реализован на этом проходе — здесь только текстовый .docx для ревью/копирайтера.

Экспортируется ТОЛЬКО текст, готовый к публикации (title/meta/H1/lead/H2-пассажи/
baseline-секции/FAQ) — не JSON-метаданные аудита (word_count, snippet_score и т.п.),
те остаются в block_c.json для машинной проверки.

Модель-писатель, несмотря на инструкции, иногда возвращает в text остаточный
markdown (**жирный**, ## подзаголовки, > цитаты, | pipe | таблицы). Раньше это
печаталось сырьём одним абзацем — теперь конвертируется в реальные элементы Word.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

from schemas import block_b as B
from schemas import block_c as C

_BULLET_LINE_RE = re.compile(r"^\s*[-*+]\s+(.*)$")
_NUMBERED_LINE_RE = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_HEADING_RE = re.compile(r"^\s*(#{1,6})\s+(.*?)\s*#*\s*$")
_QUOTE_RE = re.compile(r"^\s*>\s?(.*)$")
_HR_RE = re.compile(r"^\s*([-*_])(?:\s*\1){2,}\s*$")
_PIPE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")
_PIPE_SEP_RE = re.compile(r"^[\s:|-]+$")

_INLINE_TOKEN_RE = re.compile(
    r"(\*\*.+?\*\*|__.+?__|\*(?!\s)[^*\n]+?(?<!\s)\*|_(?!\s)[^_\n]+?(?<!\s)_|`[^`\n]+?`|\[[^\]]+?\]\([^)\s]+?\))"
)
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")

_LIST_NUMBER_ABSTRACT_NUM_ID = "7"
_BASELINE_TYPE_VALUES = {t.value for t in B.BaselineSectionType}


def _strip_markdown(text: str) -> str:
    """Плоский текст без inline-разметки — для мест, где нельзя добавлять runs (заголовки)."""
    text = _LINK_RE.sub(r"\1 (\2)", text)
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), text)
    text = re.sub(r"(?<!\*)\*(?!\s)([^*\n]+?)(?<!\s)\*(?!\*)|_(?!\s)([^_\n]+?)(?<!\s)_",
                  lambda m: m.group(1) or m.group(2), text)
    text = text.replace("`", "")
    return text.strip()


def _add_inline_runs(paragraph, text: str) -> None:
    """Разбирает **жирный**/*курсив*/`код`/[текст](ссылка) в runs одного абзаца."""
    text = text.rstrip()
    pos = 0
    for m in _INLINE_TOKEN_RE.finditer(text):
        if m.start() > pos:
            paragraph.add_run(text[pos : m.start()])
        tok = m.group(0)
        if tok.startswith(("**", "__")):
            paragraph.add_run(tok[2:-2]).bold = True
        elif tok.startswith(("*", "_")):
            paragraph.add_run(tok[1:-1]).italic = True
        elif tok.startswith("`"):
            run = paragraph.add_run(tok[1:-1])
            run.font.name = "Consolas"
        else:  # [text](url)
            lm = _LINK_RE.match(tok)
            paragraph.add_run(f"{lm.group(1)} ({lm.group(2)})" if lm else tok)
        pos = m.end()
    if pos < len(text):
        paragraph.add_run(text[pos:])
    if not paragraph.runs:
        paragraph.add_run("")


def _add_paragraph(doc: "Document", text: str, *, style: str | None = None):
    p = doc.add_paragraph(style=style) if style else doc.add_paragraph()
    _add_inline_runs(p, text)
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
    table.style = "Light Grid Accent 1"
    for r_idx, row in enumerate(rows):
        for c_idx in range(cols):
            cell = table.rows[r_idx].cells[c_idx]
            cell.text = ""
            _add_inline_runs(cell.paragraphs[0], row[c_idx] if c_idx < len(row) else "")
            if r_idx == 0:
                for run in cell.paragraphs[0].runs:
                    run.bold = True


def _new_numbering_instance(doc: "Document") -> str | None:
    """Регистрирует новый <w:num> для отдельного нумерованного списка (иначе Word
    печатает все "List Number"-абзацы документа сквозным списком). Возвращает None,
    если в шаблоне нет ожидаемого abstractNum — тогда вызывающий откатывается на
    стиль "List Number" без своего numId (сквозная нумерация, но не сбой)."""
    try:
        numbering_part = doc.part.numbering_part
        numbering_elem = numbering_part.element
    except (NotImplementedError, KeyError, AttributeError):
        return None

    abstract_ids = {n.get(qn("w:val")) for n in numbering_elem.findall(qn("w:abstractNum") + "/" + qn("w:abstractNumId"))}
    abstract_ids |= {n.get(qn("w:abstractNumId")) for n in numbering_elem.findall(qn("w:abstractNum"))}
    abstract_ids.discard(None)
    target = _LIST_NUMBER_ABSTRACT_NUM_ID if _LIST_NUMBER_ABSTRACT_NUM_ID in abstract_ids else (
        sorted(abstract_ids, key=lambda x: int(x) if str(x).isdigit() else 0)[0] if abstract_ids else None
    )
    if target is None:
        return None

    existing_ids = [int(n.get(qn("w:numId"))) for n in numbering_elem.findall(qn("w:num")) if n.get(qn("w:numId"))]
    new_id = str(max(existing_ids, default=0) + 1)
    new_num = OxmlElement("w:num")
    new_num.set(qn("w:numId"), new_id)
    abstract_ref = OxmlElement("w:abstractNumId")
    abstract_ref.set(qn("w:val"), target)
    new_num.append(abstract_ref)
    numbering_elem.append(new_num)
    return new_id


def _set_paragraph_num_id(paragraph, num_id: str) -> None:
    pPr = paragraph._p.get_or_add_pPr()
    numPr = OxmlElement("w:numPr")
    ilvl = OxmlElement("w:ilvl")
    ilvl.set(qn("w:val"), "0")
    numId = OxmlElement("w:numId")
    numId.set(qn("w:val"), num_id)
    numPr.append(ilvl)
    numPr.append(numId)
    pPr.append(numPr)


def _add_markdown_text(doc: "Document", text: str) -> None:
    """text -> абзацы / списки / цитаты / pipe-таблицы + inline-разметка."""
    lines = (text or "").splitlines()
    i = 0
    current_num_id: str | None = None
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
            current_num_id = None
            continue

        heading_match = _HEADING_RE.match(line)
        quote_match = _QUOTE_RE.match(line)
        bullet_match = _BULLET_LINE_RE.match(line)
        numbered_match = _NUMBERED_LINE_RE.match(line)

        if _HR_RE.match(line):
            current_num_id = None
        elif heading_match:
            current_num_id = None
            level = min(len(heading_match.group(1)) + 2, 4)  # ## внутри пассажа -> H4, не ломает иерархию H2
            doc.add_heading(_strip_markdown(heading_match.group(2)), level=level)
        elif quote_match:
            current_num_id = None
            _add_paragraph(doc, quote_match.group(1), style="Quote")
        elif bullet_match:
            current_num_id = None
            _add_paragraph(doc, bullet_match.group(1), style="List Bullet")
        elif numbered_match:
            if current_num_id is None:
                current_num_id = _new_numbering_instance(doc)
            p = _add_paragraph(doc, numbered_match.group(1), style="List Number")
            if current_num_id:
                _set_paragraph_num_id(p, current_num_id)
        else:
            current_num_id = None
            _add_paragraph(doc, line)
        i += 1


def _add_table_block(doc: "Document", table: "C.TableBlock", *, print_heading: bool = True) -> None:
    if not table.rows:
        table_note = doc.add_paragraph()
        table_note.add_run(f"[Таблица: {table.table_type.value}, {table.row_count}×{table.col_count}]").italic = True
        return

    if table.heading and print_heading:
        doc.add_heading(table.heading, level=3)
    cols = max(table.col_count, max((len(r.cells) for r in table.rows), default=table.col_count), 1)
    docx_table = doc.add_table(rows=len(table.rows), cols=cols)
    docx_table.style = "Light Grid Accent 1"
    for row_idx, row in enumerate(table.rows):
        for col_idx, cell in enumerate(row.cells):
            if col_idx >= cols:
                break
            docx_cell = docx_table.rows[row_idx].cells[col_idx]
            docx_cell.text = cell.text
            if cell.is_header:
                for run in docx_cell.paragraphs[0].runs:
                    run.bold = True


def build_block_c_docx(block_c: "C.BlockCArtifact") -> "Document":
    doc = Document()

    doc.add_heading(block_c.title, level=0)

    meta_table = doc.add_table(rows=3, cols=2)
    meta_table.style = "Light Grid Accent 1"
    for row, (label, value) in zip(
        meta_table.rows, [("Title", block_c.title), ("Meta description", block_c.meta_description), ("H1", block_c.h1)]
    ):
        row.cells[0].text = label
        row.cells[1].text = value
    doc.add_paragraph()

    if block_c.toc:
        doc.add_heading("Оглавление", level=2)
        for entry in block_c.toc:
            doc.add_paragraph(entry.heading, style="List Bullet")

    doc.add_heading(block_c.h1, level=1)
    lead_p = doc.add_paragraph()
    _add_inline_runs(lead_p, block_c.lead.text or "")
    for run in lead_p.runs:
        run.italic = True

    tables_by_heading: dict[str, list["C.TableBlock"]] = {}
    unmatched_tables: list["C.TableBlock"] = []
    passage_headings = {p.h2_ref for p in block_c.passages}
    for table in block_c.tables:
        if table.heading and table.heading in passage_headings:
            tables_by_heading.setdefault(table.heading, []).append(table)
        else:
            unmatched_tables.append(table)

    for passage in block_c.passages:
        doc.add_heading(passage.h2_ref, level=2)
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
        doc.add_heading(section.section_type, level=2)
        _add_markdown_text(doc, section.text)

    if block_c.faq.questions:
        doc.add_heading("Часто задаваемые вопросы", level=2)
        for q in block_c.faq.questions:
            question_p = doc.add_paragraph()
            run = question_p.add_run(q.question)
            run.bold = True
            run.font.size = Pt(12)
            _add_markdown_text(doc, q.answer)

    for section in true_baseline_sections:
        doc.add_heading(section.section_type, level=2)
        _add_markdown_text(doc, section.text)

    return doc


def save_block_c_docx(block_c: "C.BlockCArtifact", path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    build_block_c_docx(block_c).save(str(path))
    return path
