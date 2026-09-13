"""
extract_competitor_h2_for_intent_library.py — вытаскивает все H2 (и H3) из
свежесохранённых страниц конкурентов в input/ (не привязано к одному проекту —
цель здесь пополнение общей library/betting/intents.json, не Block A одной
страницы), сверяет каждый заголовок с УЖЕ существующими intent_id в каталоге
через intent_library.matcher, и печатает: что уже покрыто, и что осталось
непокрытым (сгруппировано по частоте) — на разбор вместе с человеком, какие
из этого новые интенты.

Ничего не пишет в library/betting/intents.json само — только отчёт. Дозапись
делаем вручную, по итогам разбора.

Запуск: cd "AI agent content" && python3 scripts/extract_competitor_h2_for_intent_library.py
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_a.collector_competitors import load_competitor_pages
from intent_library import matcher as M
from intent_library import store as ST

_NEW_PAGES_LIST = _ROOT / "scripts" / "_new_competitor_pages.txt"  # см. подготовку ниже


def _normalize_for_dedup(text: str) -> str:
    return " ".join(text.strip().lower().split())


def main() -> None:
    paths = [Path(line) for line in _NEW_PAGES_LIST.read_text(encoding="utf-8").splitlines() if line.strip()]
    print(f"Страниц: {len(paths)}")

    pages = load_competitor_pages(paths)
    intents = ST.load_intents("betting")
    print(f"Интентов в каталоге: {[i.intent_id for i in intents]}\n")

    all_h2h3: list[tuple[str, str]] = []  # (heading_text, source_file)
    for page, path in zip(pages, paths):
        for h in page.headings:
            if h.level in (2, 3):
                all_h2h3.append((h.text.strip(), path.name))

    print(f"Всего H2/H3 (с повторами по страницам): {len(all_h2h3)}")

    by_norm: dict[str, list[str]] = {}
    for text, _src in all_h2h3:
        norm = _normalize_for_dedup(text)
        if not norm:
            continue
        by_norm.setdefault(norm, []).append(text)

    print(f"Уникальных нормализованных заголовков: {len(by_norm)}\n")

    matched_by_intent: dict[str, list[str]] = {i.intent_id: [] for i in intents}
    unmatched: Counter[str] = Counter()
    unmatched_original: dict[str, str] = {}

    for norm, occurrences in by_norm.items():
        original = occurrences[0]
        hit_any = False
        for intent in intents:
            if M.text_matches_patterns(original, intent.query_patterns):
                matched_by_intent[intent.intent_id].append(original)
                hit_any = True
        if not hit_any:
            unmatched[norm] += len(occurrences)
            unmatched_original[norm] = original

    print("=== Уже покрыто существующими intent_id ===")
    for intent_id, headings in matched_by_intent.items():
        print(f"\n{intent_id} ({len(headings)} заголовков):")
        for h in headings[:15]:
            print(f"  - {h}")
        if len(headings) > 15:
            print(f"  ... и ещё {len(headings) - 15}")

    print(f"\n=== НЕ покрыто ({len(unmatched)} уникальных, показаны топ-80 по частоте) ===")
    for norm, count in unmatched.most_common(80):
        print(f"  [{count:>3}] {unmatched_original[norm]}")


if __name__ == "__main__":
    main()
