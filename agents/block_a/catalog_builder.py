"""
catalog_builder.py — код-построение A.2 Catalog, узкий срез (правило 1.4b):
детектор "чужих промокодов" (frequency_tier=DO_NOT_MENTION), достаточный для
антипаттерна 2.6b ("0 упоминаний чужих промокодов"). НЕ полный T1-T26 тематический
каталог мастер-промпта (20-26 семантических кластеров по бонусам/срокам/условиям
и т.п.) — та часть правила 1.4b по-прежнему не реализована, честно помечена
available=False там, где нет собранных T1-Tn данных (см. docstring pipeline.py).

Алгоритм: promo_builder.extract_promo_codes по text_bold строк SERP-выгрузки,
ограниченных top_competitor_domains (реальные конкуренты ниши, не случайные
домены, попавшие в выгрузку по шумным неймспейс-совпадениям) — минус коды,
уже подтверждённые как СВОИ через a5_pfs (Official Source Layer). Разница —
кластер "НЕ упоминать".

Обнаруженный на проекте BetBoom кейс, который обосновывает этот модуль: без
явного списка "чужих" кодов LLM в passage_writer_agent не имеет структурного
сигнала не путать SPORTS/LUXURY/BETNBET (промокоды сторонних БК/агрегаторов) со
своими VBRSPORT/SHADOWKEK/BLAST1000 — единственный барьер был "не выдумывай
факты" в user prompt, не countable-проверка.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import pfs_builder as pfs_builder_mod

from schemas import block_a as A


def build_competitor_promo_codes_cluster(
    *,
    serp_rows: list,
    competitor_domains: set[str],
    own_codes: set[str],
    brand_words: set[str] | None = None,
    local_page_texts: list[str] | None = None,
) -> "A.TnClusterRow | None":
    """
    Один кластер T-DNM ("НЕ упоминать") с чужими промокодами, встреченными на
    релевантных конкурентных доменах (competitor_domains — обычно из
    collector_serp.top_competitor_domains), за вычетом own_codes (наши коды из
    A.5 PFS). Возвращает None, если чужих кодов не нашлось — тогда антипаттерн
    2.6b проверять не на чем, это не ошибка, а честный пустой результат.

    local_page_texts (2026-09-29, реальный кейс — страница промокода Балтбет):
    body_text локально сохранённых `--competitor-page` (agents/block_a/pipeline.py
    :: `pages`), ОТДЕЛЬНО от serp_rows.text_bold. Раньше кластер видел только
    короткие сниппеты живого SERP — код агрегатора (напр. VBRSPORT у sport.vbr.ru,
    STAVKATV у stavka.tv), упомянутый глубоко в теле сохранённой страницы, но не
    попавший в bold-сниппет выдачи, "чужим" не считался. При этом
    passage_context.build_competitor_excerpts() и _plan_real_triplets_by_heading
    (agents/block_c/pipeline.py) берут материал именно из body_text тех же
    страниц — разрыв между тем, что сканируется на "чужой код", и тем, что реально
    попадает в промпт писателя. Эти страницы уже по построению чужие источники
    (оператор передал их как `--competitor-page`), доменный фильтр им не нужен —
    в отличие от serp_rows, где та же проверка домена выше защищает от общего
    шумного SERP-контекста.
    """
    own_codes_upper = {c.upper() for c in own_codes}
    domains_l = {d.lower() for d in competitor_domains}
    foreign_codes: set[str] = set()

    for row in serp_rows:
        domain = (getattr(row, "domain", "") or "").lower()
        base_domain = (getattr(row, "base_domain", "") or "").lower()
        if domain not in domains_l and base_domain not in domains_l:
            continue
        text_bold = getattr(row, "text_bold", None) or ""
        for code in pfs_builder_mod.extract_promo_codes(text_bold, exclude_words=brand_words):
            if code.upper() not in own_codes_upper:
                foreign_codes.add(code)

    for text in local_page_texts or []:
        for code in pfs_builder_mod.extract_promo_codes(text, exclude_words=brand_words):
            if code.upper() not in own_codes_upper:
                foreign_codes.add(code)

    if not foreign_codes:
        return None

    return A.TnClusterRow(
        # T20 — тот же id, что мастер-промпт использует в собственном примере
        # правила 2.6b/2.6c для кластера "конкурентные коды" (не совпадение).
        cluster_id="T20",
        cluster_name="Чужие промокоды (конкурентные БК/агрегаторы)",
        frequency_tier=A.FrequencyTier.DO_NOT_MENTION,
        main_words=sorted(foreign_codes),
    )
