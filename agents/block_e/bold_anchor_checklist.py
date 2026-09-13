"""
bold_anchor_checklist.py — код-проверка X.8/CHECK п.1-3 (v7.3/v8.2): "Все
Bold-anchor из B.5 присутствуют в тексте дословно", "в первых 1-3 предложениях",
"длина/анатомия в норме". Тот же паттерн, что vertex_audit.py/canonical_predicate_
report.py — Block E сопоставляет A.10 (Block A, кандидаты якорей) с финальным
текстом Block C НЕЗАВИСИМО, не полагаясь на то, что Block C сам себя оценил.

Матчинг H2 -> Bold-anchor делается ЗДЕСЬ (не в Block A/C): семьи A.10 не знают
про Skeleton (строятся раньше него), поэтому "какой семье соответствует какой
H2" может определить только код, у которого на руках оба артефакта одновременно
— ровно ситуация Block E ("сверка результата всех блоков", см. docstring
aggregator.py). Эвристика матчинга — общие слова между parent_phrase и heading
(+ его GSC-осью) — не идеальна (см. предостережение в docstring
build_bold_anchor_checklist), но детерминирована и объяснима.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from agents.block_c.bold_anchor_validator import find_anchor_in_passage, validate_anchor_anatomy

_WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)


def _tokenize(text: str) -> set[str]:
    return set(_WORD_RE.findall(text.lower()))


def match_family_to_heading(heading: str, axis_keywords: list[str], families: list[dict]) -> dict | None:
    """Семья с максимальным пересечением слов с heading+его осевыми словами; ничья -> первая по fs_adjusted."""
    target_words = _tokenize(heading) | {w.lower() for w in axis_keywords}
    best: dict | None = None
    best_score = 0
    for family in families:
        family_words = set(str(family.get("parent_phrase", "")).split())
        score = len(family_words & target_words)
        if score > best_score or (score == best_score and score > 0 and best is not None and family.get("fs_adjusted", 0) > best.get("fs_adjusted", 0)):
            best_score = score
            best = family
    return best if best_score > 0 else None


def build_bold_anchor_checklist(
    *, families: list[dict], content_rows: list[dict], passage_texts_by_heading: dict[str, str]
) -> dict:
    """
    content_rows: [{"heading": str, "axis_keywords": list[str]}, ...] — content-H2
    Block B со своими осевыми словами (если есть).

    Возвращает сводку: matched (сколько H2 нашли себе семью), found_verbatim
    (сколько из matched реально нашлись в тексте), anatomy_ok (все ли назначенные
    anchor проходят анатомию X.1), details (по каждому H2 — для отладки/отчёта).
    """
    details: list[dict] = []
    matched = 0
    found_verbatim = 0
    anatomy_failures: list[str] = []
    used_phrases: set[str] = set()

    for row in content_rows:
        heading = row["heading"]
        # Каждая семья назначается не более чем одному H2 (1:1, не 1:N) — иначе
        # самая "богатая" семья перетягивает на себя все заголовки подряд, а
        # остальные H2 остаются без проверяемого anchor вообще.
        available_families = [f for f in families if f["parent_phrase"] not in used_phrases]
        family = match_family_to_heading(heading, row.get("axis_keywords", []), available_families)
        if family is None:
            details.append({"heading": heading, "matched_anchor": None, "found": None})
            continue
        used_phrases.add(family["parent_phrase"])
        matched += 1
        anchor = family["parent_phrase"]
        anatomy_ok, anatomy_problems = validate_anchor_anatomy(anchor)
        if not anatomy_ok:
            anatomy_failures.append(f"{anchor!r}: {'; '.join(anatomy_problems)}")

        passage_text = passage_texts_by_heading.get(heading, "")
        found = find_anchor_in_passage(anchor, passage_text) if passage_text else False
        if found:
            found_verbatim += 1
        details.append({"heading": heading, "matched_anchor": anchor, "found": found, "anatomy_ok": anatomy_ok})

    return {
        "matched": matched,
        "found_verbatim": found_verbatim,
        "coverage_pct": round(100 * found_verbatim / matched, 2) if matched else None,
        "anatomy_failures": anatomy_failures,
        "details": details,
    }
