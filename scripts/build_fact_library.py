"""
build_fact_library.py — универсальный раннер фактовой библиотеки поверх
fact_library/build.py: любая пара (vertical, entity) + список файлов, без
нового .py-скрипта на каждый бренд (BACKLOG.md fact_library п.2).

--entity пустой/не задан -> niche-режим: факты уровня ниши (закон/регулирование/
налоги/рынок, не про один бренд), entity=None -> library/<vertical>/_generic/
(BACKLOG.md fact_library п.3).

Поддерживаемые форматы источника: .html .mhtml .docx .pdf .txt .md
(fact_library/ingest.py). Крупные документы (> --chunk-chars символов после
очистки — законы, многостраничные PDF-регламенты) автоматически режутся на
куски ПЕРЕД извлечением: один вызов модели на весь 30-страничный документ не
покрывает текст целиком (риск усечения по выходным токенам), а порезанный на
куски документ экстрактор видит как несколько независимых документов — тот же
контракт «1 вызов на документ», просто документов больше.

После записи индекс library/<vertical>/index.db пересобирается на ВСЕХ
сущностях ниши (store.list_entities), не только на только что обработанной —
иначе рискуем стереть индекс остальных брендов (см. докстринг store.list_entities).

Примеры:
    python3 scripts/build_fact_library.py --vertical betting --entity Fonbet \\
        --official-domain fon.bet input/PRAVILA_AZARTNIH_IGR__FONKOR__07.09.2026.pdf

    python3 scripts/build_fact_library.py --vertical betting \\
        input/Законы.md   # --entity опущен -> _generic

Extractor по умолчанию — OpenRouter (тот же выбор, что в существующих
build_fact_library_betcity.py/ligastavok.py), --extractor headless — через
`claude -p` (agents/headless_claude.py), без OPENROUTER_API_KEY.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from fact_library import build, store
from fact_library.extractor_agent import (
    HeadlessFactExtractorClient,
    OpenRouterFactExtractorClient,
)


def _make_extractor(name: str):
    if name == "openrouter":
        return OpenRouterFactExtractorClient()
    if name == "headless":
        return HeadlessFactExtractorClient()
    raise ValueError(f"неизвестный extractor: {name}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vertical", required=True)
    ap.add_argument("--entity", default=None, help="Пусто/не задан -> факты уровня ниши (_generic)")
    ap.add_argument("--official-domain", default=None)
    ap.add_argument("--threshold", type=int, default=3, help="Порог доменов для SERP-3+ (по умолчанию 3)")
    ap.add_argument("--chunk-chars", type=int, default=40_000, help="0 -> не резать крупные документы")
    ap.add_argument("--extractor", choices=("openrouter", "headless"), default="openrouter")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("files", nargs="+", help="Пути к .html/.mhtml/.docx/.pdf/.txt/.md")
    args = ap.parse_args()

    entity = args.entity or None
    label = entity or "_generic (уровень ниши)"
    print(f"=== Fact library: vertical={args.vertical} entity={label} extractor={args.extractor} ===")
    for p in args.files:
        print(f"  - {p}")

    report, facts = build.build_library(
        vertical=args.vertical,
        entity=entity,
        competitor_paths=args.files,
        extractor=_make_extractor(args.extractor),
        official_domain=args.official_domain,
        threshold=args.threshold,
        chunk_chars=args.chunk_chars or None,
        dry_run=args.dry_run,
    )

    print("\n=== BuildReport ===")
    print(report.model_dump_json(indent=2))

    by_verif: dict[str, int] = {}
    for f in facts:
        by_verif[f.verification.value] = by_verif.get(f.verification.value, 0) + 1
    print(f"\nВсего фактов в библиотеке ({label}) после прогона: {len(facts)}  по verification: {by_verif}")

    if not args.dry_run:
        all_entities = store.list_entities(args.vertical)
        idx = store.build_sqlite_index(args.vertical, all_entities)
        print(f"\nКанон:               {store.facts_path(args.vertical, entity)}")
        print(f"SQLite-индекс (все {len(all_entities)} сущностей ниши): {idx}")


if __name__ == "__main__":
    main()
