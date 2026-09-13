"""
build_fact_library_betcity.py — прогон фактовой библиотеки на реальных страницах
конкурентов BetCity (мобильное приложение), лежащих в input/.

vertical = betting, entity = BetCity. Официального домена (betcity.ru) среди
сохранённых страниц нет -> OSL-слой не сработает, факты держатся на консенсусе
конкурентов (>=THRESHOLD источников -> SERP-3+). Всё слабее -> SERP-1-2/dropped.

LLM-экстрактор — OpenRouterFactExtractorClient (openrouter.ai, нужен
OPENROUTER_API_KEY) по прямому требованию пользователя: «все вызовы по api
xml river / openrouter делать как указано в пайплайне». 1 реальный вызов модели
на документ. build_library идемпотентен и АДДИТИВЕН: дедуп по Fact.id + doc_hash,
locked-факты не перетираются, corrections.yaml применяется заново — поэтому
повторный прогон с расширенным списком файлов только усиливает консенсус, не
плодит дубли.

Запуск: cd "AI agent content" && python3 scripts/build_fact_library_betcity.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from fact_library import build, store
from fact_library.extractor_agent import OpenRouterFactExtractorClient

VERTICAL = "betting"
ENTITY = "BetCity"
OFFICIAL_DOMAIN = "betcity.ru"  # среди файлов не встречается — оставлено для будущих прогонов
THRESHOLD = 3  # выбор пользователя: только консенсус >=3 или official -> SERP-3+

_INPUT = _ROOT / "input"

# Все сохранённые в input/ страницы про мобильное приложение BetCity/Бетсити
# (Android APK, iOS, App Store, RuStore, обзоры). Лига Ставок и юр. справочные
# страницы (законы о букмекерах, список разрешённых БК, ст. 27) СЮДА НЕ входят —
# это не источники фактов о продукте BetCity.
_KEYWORDS = ("бетсити", "бетстити", "бет1сити", "1бетсити", "betcity")
_EXCLUDE = ("лига ставок", "liga stavok", "ligastavok")


def _discover_competitor_files() -> list[Path]:
    out: list[Path] = []
    for p in sorted(_INPUT.glob("*.html")) + sorted(_INPUT.glob("*.mhtml")):
        name = p.name.lower()
        if any(x in name for x in _EXCLUDE):
            continue
        if any(k in name for k in _KEYWORDS):
            out.append(p)
    return out


def main() -> None:
    competitor_files = _discover_competitor_files()
    if len(competitor_files) < 3:
        raise SystemExit(
            f"Найдено только {len(competitor_files)} страниц BetCity в {_INPUT} — мало для консенсуса.\n"
            + "\n".join(f"  {p.name}" for p in competitor_files)
        )

    print(f"=== Fact library BetCity: {len(competitor_files)} документ(ов), extractor=OpenRouter ===")
    for p in competitor_files:
        print(f"  - {p.name}")

    report, facts = build.build_library(
        vertical=VERTICAL,
        entity=ENTITY,
        competitor_paths=list(competitor_files),
        extractor=OpenRouterFactExtractorClient(),
        official_domain=OFFICIAL_DOMAIN,
        threshold=THRESHOLD,
    )

    print("\n=== BuildReport ===")
    print(report.model_dump_json(indent=2))

    print("\n=== Факты, попавшие в библиотеку (ACTIVE/CONFLICTED) ===")
    by_verif: dict[str, int] = {}
    for f in sorted(facts, key=lambda x: x.id):
        by_verif[f.verification.value] = by_verif.get(f.verification.value, 0) + 1
        conf = f" [CONFLICT: {', '.join(c.value for c in f.conflicts)}]" if f.conflicts else ""
        print(f"  {f.verification.value:8} x{f.consensus_count} {f.id}")
        print(f"           {f.statement_ru}{conf}")
    print(f"\nПо verification: {by_verif}")

    idx = store.build_sqlite_index(VERTICAL, [ENTITY])
    print(f"\nSQLite-индекс: {idx}")
    print(f"Канон:        {store.facts_path(VERTICAL, ENTITY)}")
    print(f"Отброшено:    {store.dropped_path(VERTICAL, ENTITY)}")


if __name__ == "__main__":
    main()
