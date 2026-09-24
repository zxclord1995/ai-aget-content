"""
live_serp_collector.py — живой сбор SERP по топ-N частотным запросам страницы
(запрос оператора 2026-09-16: "должен собирать данные из выдачи по 20 самым
частотным запросам и анализировать выдачу, вытаскивать bolds и топ. Фетчить
конкурентов и делать то же самое, что и с сохранёнными версиями страниц").

Устройство: chistый код-оркестратор поверх двух уже существующих реальных
клиентов — integrations/serp_client.py (XMLRIVER, Google SERP) и
agents/block_a/collector_competitors.fetch_competitor_page (живой HTTP-фетч).
Ничего не решает семантически — просто дёргает готовые кирпичи N раз и
агрегирует результат в те же типы (SerpSnippetRow, CompetitorPage), что и
офлайн-путь через файлы, чтобы agents/block_a/pipeline.py не отличал источник
(см. параметры extra_serp_rows/extra_competitor_pages в build_block_a_artifact).

Запросы для сбора — топ-N по частоте из ЛЮБОГО источника вида
"запрос+частота" (GSC-выгрузка или её fallback: Wordstat/Ahrefs-экспорт —
agents/block_a/collector_gsc.py читает оба одним и тем же парсером, см. его
докстринг). Если источника частот нет вовсе — сбор не запускается (вызывающая
сторона решает, использовать ли одиночный serp по target_query).

Отказоустойчивость по духу той же идеи, что и agents/preflight.py: недоступность
XMLRIVER — это вопрос ДО начала генерации (preflight.check_xmlriver), не сюда;
здесь же — ПОСЛЕ preflight, отдельный запрос из 20 может транзиентно упасть
(тот же "код=500, перезапрос", что встречался вживую) без прекращения всего
сбора — теряем 1 запрос из 20, не всю живую выдачу.
"""

from __future__ import annotations

import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from agents.block_a import collector_competitors as collector_competitors_mod
from agents.block_a import collector_serp as collector_serp_mod
from integrations import serp_client as serp_client_mod

DEFAULT_QUERY_LIMIT = 20
DEFAULT_COMPETITOR_LIMIT = 2


def select_top_queries(gsc_rows: list, *, limit: int = DEFAULT_QUERY_LIMIT) -> list[str]:
    """Топ-N запросов по частоте (impressions/число запросов/volume — см.
    collector_gsc.py). gsc_rows — любой источник, распознанный parse_gsc_export()."""
    ranked = sorted(gsc_rows, key=lambda r: r.impressions, reverse=True)
    return [r.query for r in ranked[:limit]]


@dataclass(frozen=True)
class LiveSerpCollectionResult:
    rows: list  # list[SerpSnippetRow]
    related_questions: list[str]
    failed_queries: list[str]  # запросы, на которых xmlriver не ответил после ретраев


def collect_live_serp(
    queries: list[str], *, user_id: str | None = None, api_key: str | None = None, groupby: int = 10
) -> LiveSerpCollectionResult:
    """
    Один живой SERP-запрос XMLRIVER на каждый из queries, агрегация в общий
    список SerpSnippetRow (тот же тип, что parse_serp_bold_export отдаёт из
    файла). Одиночный сбойный запрос не прерывает весь сбор — см. докстринг
    модуля; если СБОИЛИ ВСЕ запросы, это уже сигнал вызывающей стороне (пустой
    result.rows при непустом failed_queries), не тихая деградация.
    """
    rows: list = []
    related_questions: list[str] = []
    failed_queries: list[str] = []

    for query in queries:
        try:
            result = serp_client_mod.fetch_google_serp(
                query, user_id=user_id, api_key=api_key, groupby=groupby
            )
        except Exception:
            failed_queries.append(query)
            continue
        rows.extend(result.rows)
        related_questions.extend(result.related_questions)

    return LiveSerpCollectionResult(rows=rows, related_questions=related_questions, failed_queries=failed_queries)


def _exclude_own_domain(rows: list, own_domain: str | None) -> list:
    """
    У1 / exclude_own_urls (SPEC-перестройка legalbet-text, П1 "паспорт съёма"):
    строки живого SERP с base_domain сайта-публикатора отфильтровываются ДО
    того, как они попадут в bold-семьи/подсчёт конкурентов — иначе на повторных
    харвестах модель учится на собственном ранее опубликованном выводе, а не на
    выдаче конкурентов. own_domain=None -> фильтр не применяется (обратная
    совместимость: до этой правки исключения не было вообще).
    """
    if not own_domain:
        return rows
    needle = own_domain.lower().removeprefix("www.")
    return [r for r in rows if needle not in r.base_domain.lower()]


def select_new_competitor_urls(
    rows: list, *, existing_domains: set[str], limit: int = DEFAULT_COMPETITOR_LIMIT
) -> list[str]:
    """
    Топ-`limit` доменов по покрытию среди rows (collector_serp.top_competitor_domains
    — тот же код, что уже использует 1.4f), за вычетом доменов, которые уже есть
    среди сохранённых/переданных вручную страниц (existing_domains) — живой фетч
    ДОПОЛНЯЕТ ручной набор 1-2 страницами, не дублирует то, что уже есть (правка
    по прямому ответу оператора: "будет также на входе сохранёнки, но и с топа
    можно взять 1-2 конкурента").
    """
    ranked = collector_serp_mod.top_competitor_domains(rows)
    url_by_domain: dict[str, str] = {}
    best_position: dict[str, int] = {}
    for row in rows:
        if row.position is None:
            continue
        if row.base_domain not in best_position or row.position < best_position[row.base_domain]:
            best_position[row.base_domain] = row.position
            url_by_domain[row.base_domain] = row.url

    selected: list[str] = []
    for domain, _n_queries in ranked:
        if domain in existing_domains:
            continue
        url = url_by_domain.get(domain)
        if not url:
            continue
        selected.append(url)
        if len(selected) >= limit:
            break
    return selected


@dataclass(frozen=True)
class LiveCollectionOutcome:
    serp_rows: list
    competitor_pages: list
    warnings: list[str]


def collect_live_serp_and_competitors(
    gsc_rows: list,
    *,
    existing_competitor_domains: set[str],
    user_id: str | None = None,
    api_key: str | None = None,
    query_limit: int = DEFAULT_QUERY_LIMIT,
    competitor_limit: int = DEFAULT_COMPETITOR_LIMIT,
    own_domain: str | None = None,
) -> LiveCollectionOutcome:
    """Точка входа для agents/block_a/pipeline.py — весь живой сбор одним вызовом."""
    warnings: list[str] = []
    if not gsc_rows:
        return LiveCollectionOutcome(serp_rows=[], competitor_pages=[], warnings=[])

    queries = select_top_queries(gsc_rows, limit=query_limit)
    serp_result = collect_live_serp(queries, user_id=user_id, api_key=api_key)
    if serp_result.failed_queries:
        warnings.append(
            f"Живой SERP (XMLRIVER): {len(serp_result.failed_queries)} из {len(queries)} "
            f"запросов не ответили после ретраев: {serp_result.failed_queries}"
        )
    live_rows = _exclude_own_domain(serp_result.rows, own_domain)
    if not live_rows:
        warnings.append("Живой SERP (XMLRIVER): ни один из топ-запросов не дал результата.")
        return LiveCollectionOutcome(serp_rows=[], competitor_pages=[], warnings=warnings)

    urls = select_new_competitor_urls(
        live_rows, existing_domains=existing_competitor_domains, limit=competitor_limit
    )
    pages = []
    for url in urls:
        page = collector_competitors_mod.fetch_competitor_page(url)
        if page is None:
            warnings.append(f"Живой фетч конкурента не удался: {url}")
            continue
        pages.append(page)

    return LiveCollectionOutcome(serp_rows=live_rows, competitor_pages=pages, warnings=warnings)
