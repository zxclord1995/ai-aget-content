"""
prep_betcity_v3_inputs.py — подготовка РЕАЛЬНЫХ входов Block A для прогона v3
страницы «приложение Бетсити скачать на Андроид и Айфон».

В отличие от прогона v1 (там был placebo-вес 100 на каждый из 18 запросов и НИ
ОДНОЙ SERP-строки), здесь:

  1. GSC-подобная выгрузка строится из РЕАЛЬНОЙ частотности Wordstat
     (input/wordstat_top_queries (3).xlsx — «Топ частотных запросов
     "скачать бетсити", 09.08.2026—09.09.2026»): колонка «Число запросов» ->
     Impressions. Это законный источник относительной частотности осей
     (1.4c/1.4h), а не выдуманные веса.
  2. SERP-выгрузка в формате bbbold.xlsx (лист 'results') собирается вживую
     через integrations/serp_client.py -> xmlriver (реальный Google SERP,
     loc=2643 Россия) по топ-N запросам. Даёт a6_csm / a16 / a3 / PAA и
     реальные competitor-домены для 1.4h.

Оба файла кладутся в projects/bk_betcity_mobilnoe_prilozhenie/input/ и дальше
потребляются штатным block_a_pipeline.run_block_a без правок кода пайплайна.

Запуск: cd "AI agent content" && python3 scripts/prep_betcity_v3_inputs.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import openpyxl

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from integrations.serp_client import fetch_google_serp

_INPUT = _ROOT / "input"
_PROJECT_INPUT = _ROOT / "projects" / "bk_betcity_mobilnoe_prilozhenie" / "input"
_WORDSTAT = _INPUT / "wordstat_top_queries (3).xlsx"

_GSC_OUT = _PROJECT_INPUT / "gsc_from_wordstat_v3.xlsx"
_SERP_OUT = _PROJECT_INPUT / "serp_export_xmlriver_v3.xlsx"
_PAA_OUT = _PROJECT_INPUT / "serp_paa_v3.txt"

# Сколько верхних запросов Wordstat отправлять в живой SERP-сбор. 14 — покрывает
# CORE + все 4 морфо-оси (андроид / айфон / официальный сайт / бесплатно / apk)
# без раздувания числа платных запросов к xmlriver.
_SERP_QUERY_LIMIT = 14


def _read_wordstat() -> list[tuple[str, int]]:
    wb = openpyxl.load_workbook(_WORDSTAT, read_only=True, data_only=True)
    ws = wb["Data"]
    rows: list[tuple[str, int]] = []
    for i, row in enumerate(ws.iter_rows(values_only=True)):
        if i == 0:
            continue
        q = (row[0] or "").strip() if isinstance(row[0], str) else None
        if not q:
            continue
        try:
            cnt = int(row[1])
        except (TypeError, ValueError):
            continue
        rows.append((q, cnt))
    return rows


def _write_gsc(rows: list[tuple[str, int]]) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Queries"
    ws.append(["Query", "Impressions", "Clicks", "CTR", "Position"])
    for q, cnt in rows:
        ws.append([q, cnt, 0, None, None])
    _PROJECT_INPUT.mkdir(parents=True, exist_ok=True)
    wb.save(_GSC_OUT)
    print(f"[gsc] {len(rows)} запросов -> {_GSC_OUT.name} (Impressions = реальное «Число запросов» Wordstat)")


def _build_serp(queries: list[str]) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "results"
    ws.append(["query", "pos", "url", "domain", "base_domain", "title_bold", "text_bold", "is_featured"])

    paa_all: list[str] = []
    total_rows = 0
    for qi, q in enumerate(queries, start=1):
        print(f"[serp {qi}/{len(queries)}] {q!r} ...", flush=True)
        try:
            res = fetch_google_serp(q, groupby=10)
        except Exception as exc:  # xmlriver/сеть — фиксируем и продолжаем
            print(f"  ! ошибка xmlriver: {exc}")
            continue
        for r in res.rows:
            ws.append([
                r.query, r.position, r.url, r.domain, r.base_domain,
                r.title_bold or "", r.text_bold or "", bool(r.is_featured),
            ])
            total_rows += 1
        for pq in res.related_questions:
            paa_all.append(f"{q}\t{pq}")
        if res.ai_overview_present:
            paa_all.append(f"{q}\t[AI Overview present]")
        time.sleep(1.0)  # вежливость к апстриму

    wb.save(_SERP_OUT)
    print(f"[serp] {total_rows} строк по {len(queries)} запросам -> {_SERP_OUT.name}")

    _PAA_OUT.write_text("\n".join(paa_all), encoding="utf-8")
    print(f"[serp] {len(paa_all)} PAA/AI-строк -> {_PAA_OUT.name}")


def main() -> None:
    if not _WORDSTAT.exists():
        raise SystemExit(f"Нет файла Wordstat: {_WORDSTAT}")

    ws_rows = _read_wordstat()
    if not ws_rows:
        raise SystemExit("Wordstat пуст / не распознан")
    print(f"=== prep v3: {len(ws_rows)} строк Wordstat, топ: {ws_rows[0]} ===")

    _write_gsc(ws_rows)

    serp_queries = [q for q, _ in ws_rows[:_SERP_QUERY_LIMIT]]
    _build_serp(serp_queries)

    print("\nГотово. Дальше: python3 scripts/run_end_to_end_betcity_app_v3.py")


if __name__ == "__main__":
    main()
