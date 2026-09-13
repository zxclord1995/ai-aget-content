"""
build_fact_library_ligastavok.py — прогон фактовой библиотеки на страницах
конкурентов «Лига Ставок» (мобильное приложение), лежащих в input/.

vertical = betting, entity = "Лига Ставок" -> library/betting/liga_stavok/.
Официального домена ligastavok.ru среди сохранённых страниц нет (это агрегаторы и
обзорники) -> OSL не сработает, факты держатся на консенсусе конкурентов. Источников
8 -> порог >=3 набирается заметно чаще, чем на BetCity (там было 4).

Не включён input/Untitled document (2).docx — это ТЗ/структура будущей страницы,
а не факт-источник конкурента.

Запуск: cd "AI agent content" && python3 scripts/build_fact_library_ligastavok.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from fact_library import build, store
from fact_library.extractor_agent import HeadlessFactExtractorClient

VERTICAL = "betting"
ENTITY = "Лига Ставок"
OFFICIAL_DOMAIN = "ligastavok.ru"  # среди файлов не встречается — задел на будущее
THRESHOLD = 3

_INPUT = _ROOT / "input"

_PATTERNS = ["*Лига Ставок*", "*iga Stavok*", "sport.vbr.ru.html"]


def _collect() -> list[Path]:
    seen: dict[str, Path] = {}
    for pat in _PATTERNS:
        for p in _INPUT.glob(pat):
            if p.is_file() and p.suffix.lower() in (".html", ".htm", ".mhtml", ".mht", ".docx"):
                seen[p.name] = p
    return sorted(seen.values(), key=lambda p: p.name)


def main() -> None:
    files = _collect()
    if not files:
        raise SystemExit("Не найдены файлы «Лига Ставок» в input/")
    print(f"Файлов на вход: {len(files)}")
    for f in files:
        print(f"  - {f.name}")

    report, facts = build.build_library(
        vertical=VERTICAL,
        entity=ENTITY,
        competitor_paths=files,
        extractor=HeadlessFactExtractorClient(),
        official_domain=OFFICIAL_DOMAIN,
        threshold=THRESHOLD,
    )

    print("\n=== BuildReport ===")
    print(report.model_dump_json(indent=2))

    print("\n=== В библиотеке (ACTIVE/CONFLICTED) ===")
    for f in sorted(facts, key=lambda x: x.id):
        conf = f" [CONFLICT: {', '.join(c.value for c in f.conflicts)}]" if f.conflicts else ""
        print(f"  {f.verification.value:8} x{f.consensus_count} {f.id}")
        print(f"           {f.statement_ru}{conf}")

    idx = store.build_sqlite_index(VERTICAL, [ENTITY, "BetCity"])
    print(f"\nSQLite-индекс (betcity + liga_stavok): {idx}")
    print(f"Канон:     {store.facts_path(VERTICAL, ENTITY)}")
    print(f"Отброшено: {store.dropped_path(VERTICAL, ENTITY)}")


if __name__ == "__main__":
    main()
