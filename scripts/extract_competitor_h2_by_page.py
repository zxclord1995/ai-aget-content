"""
extract_competitor_h2_by_page.py — то же чтение страниц, что extract_competitor_
h2_for_intent_library.py, но БЕЗ агрегации по частоте: печатает H2/H3 постранично,
в порядке страниц из scripts/_new_competitor_pages.txt, с пометкой, какие уже
покрыты существующими intent_id библиотеки, а какие нет. Полный вывод пишется в
scripts/_h2_by_page_report.txt (для чтения целиком), в stdout — то же самое.

Запуск: cd "AI agent content" && python3 scripts/extract_competitor_h2_by_page.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_a.collector_competitors import load_competitor_pages
from intent_library import matcher as M
from intent_library import store as ST

_NEW_PAGES_LIST = _ROOT / "scripts" / "_new_competitor_pages.txt"
_OUT = _ROOT / "scripts" / "_h2_by_page_report.txt"


def main() -> None:
    paths = [Path(line) for line in _NEW_PAGES_LIST.read_text(encoding="utf-8").splitlines() if line.strip()]
    pages = load_competitor_pages(paths)
    intents = ST.load_intents("betting")

    lines: list[str] = []
    for i, (page, path) in enumerate(zip(pages, paths), start=1):
        lines.append(f"\n{'=' * 100}")
        lines.append(f"[{i}/{len(paths)}] {path.name}")
        lines.append("=" * 100)
        h2h3 = [h for h in page.headings if h.level in (2, 3)]
        if not h2h3:
            lines.append("  (H2/H3 не найдены)")
            continue
        for h in h2h3:
            tags = [intent.intent_id for intent in intents if M.text_matches_patterns(h.text, intent.query_patterns)]
            marker = f"  [{'+'.join(tags)}]" if tags else ""
            lines.append(f"  H{h.level} {h.text.strip()}{marker}")

    text = "\n".join(lines)
    _OUT.write_text(text, encoding="utf-8")
    print(text)
    print(f"\n\nПолный отчёт также записан в: {_OUT}")


if __name__ == "__main__":
    main()
