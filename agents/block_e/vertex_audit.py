"""
vertex_audit.py — код-валидатор E.2 (правило 5.1g): каждая вершина A.7 ищется
буквально в финальном тексте. Блокирует публикацию, если MISSING-вершины
составляют >=5% от total_core_impr.

Честная оговорка: реализованы только OK_PRIMARY_EXACT / OK_ALT / MISSING —
буквальный substring-поиск. OK_PRIMARY_MORPH (вершина найдена в другой
морфологической форме) требует морфологического анализатора (pymorphy2 или
аналог), которого нет в этом окружении — как и в predicate_extractor.py (Этап 3),
здесь тоже используется только substring-сопоставление, без словоформ. WRONG_H2
(вершина найдена, но не в том H2, где должна) требует структурной привязки
вершина->H2 из Block B Skeleton, которой явно нет в текущем контракте VertexRow
(есть primary_h2 как ПЛАН, но нет обратной ссылки "в каком H2 текст её реально
разместил"). Обе категории оставлены недостижимыми в текущей реализации —
задокументированный пробел, не тихая заглушка молчаливым MISSING/OK.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_e as E


def _found_in(vertex: str, text: str) -> bool:
    return vertex.lower() in text.lower()


def build_vertex_audit(
    *, vertices: list[dict], total_core_impr: int, primary_text: str, alt_text: str
) -> "E.VertexAudit":
    """
    primary_text — title+H1+lead (высоковесные позиции); alt_text — остальной
    финальный текст (пассажи+FAQ+baseline). Порядок проверки: primary -> alt ->
    MISSING.
    """
    rows = []
    for v in vertices:
        if not isinstance(v, dict) or "vertex" not in v:
            continue
        vertex = v["vertex"]
        impr_sum = v.get("impr_sum", 0)
        if _found_in(vertex, primary_text):
            status = E.VertexAuditStatus.OK_PRIMARY_EXACT
            found_in = "primary (title/H1/lead)"
        elif _found_in(vertex, alt_text):
            status = E.VertexAuditStatus.OK_ALT
            found_in = "body"
        else:
            status = E.VertexAuditStatus.MISSING
            found_in = None
        rows.append(
            E.VertexAuditRow(
                vertex=vertex, impr_sum=impr_sum, status=status, found_in=found_in,
                action=None if status != E.VertexAuditStatus.MISSING else "Добавить вершину в текст (Шаг 9)",
            )
        )
    return E.VertexAudit(total_core_impr=total_core_impr, rows=rows)
