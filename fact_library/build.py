"""
build.py — оркестратор конвейера фактовой библиотеки для одной пары (vertical, entity).

    ingest -> extract (LLM) -> normalize -> verify -> merge -> запись + xlsx

Идемпотентно: повторный прогон с теми же файлами не плодит дубли (дедуп по Fact.id
и doc_hash), не перетирает locked-факты и всегда заново применяет corrections.yaml.
dry_run=True — посчитать и вернуть, ничего не записывая на диск.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fact_library import ingest, merge, normalize, store, xlsx_io
from fact_library import verify as verify_mod
from fact_library.extractor_agent import FactExtractorClient
from schemas import fact_library as FL


def _domain_is_official(domain: str | None, official: str | None) -> bool:
    if not domain or not official:
        return False
    d, o = domain.lower().lstrip("."), official.lower().lstrip(".")
    return d == o or d.endswith("." + o)


def build_library(
    *,
    vertical: str,
    entity: str | None,
    competitor_paths: list[str | Path],
    extractor: FactExtractorClient,
    official_domain: str | None = None,
    threshold: int = verify_mod.DEFAULT_CONSENSUS_THRESHOLD,
    chunk_chars: int | None = None,
    dry_run: bool = False,
    verbose: bool = True,
) -> tuple["FL.BuildReport", list["FL.Fact"]]:
    """
    chunk_chars — если задан, крупные документы (>chunk_chars символов после
    очистки: законы, многостраничные PDF-регламенты) режутся на куски
    (ingest.split_clean_doc) ПЕРЕД extract — иначе один вызов на весь документ
    рискует не покрыть текст целиком/срезаться по выходным токенам. None (по
    умолчанию) — старое поведение, без чанкинга, как было для страниц конкурентов.
    """
    def log(msg: str) -> None:
        if verbose:
            print(msg, flush=True)

    taxonomy = store.load_taxonomy(vertical)
    if not (taxonomy.get("categories")):
        raise RuntimeError(f"Пустая таксономия {store.taxonomy_path(vertical)} — заполни categories/predicates")

    docs = (
        ingest.clean_documents_chunked(competitor_paths, max_chars=chunk_chars)
        if chunk_chars is not None
        else ingest.clean_documents(competitor_paths)
    )
    log(f"[ingest] {len(docs)} документ(ов): " + ", ".join(f"{d.source_file}({len(d.text)}c)" for d in docs))

    report = FL.BuildReport(vertical=vertical, entity=entity, docs_ingested=len(docs))
    extracted: list[FL.ExtractedFact] = []
    normalize_warnings: list[str] = []

    for doc in docs:
        batch = extractor.extract(entity=entity or "", vertical=vertical, taxonomy=taxonomy, doc=doc)
        report.raw_facts += len(batch.facts)
        kept = 0
        for raw in batch.facts:
            if not raw.about_entity:
                continue
            src = FL.SourceDoc(
                doc_hash=doc.doc_hash, domain=doc.domain, url=doc.url, source_file=doc.source_file,
                quote=raw.quote[:300],
                is_official=_domain_is_official(doc.domain, official_domain),
            )
            extracted.append(
                normalize.normalize_fact(
                    raw=raw, vertical=vertical, entity=entity, taxonomy=taxonomy, source_doc=src,
                    warnings=normalize_warnings,
                )
            )
            kept += 1
        log(f"[extract] {doc.source_file}: {len(batch.facts)} фактов, {kept} про сущность")

    report.facts_after_normalize = len(extracted)

    facts, dropped, new_predicates = verify_mod.verify_facts(
        extracted, vertical=vertical, entity=entity, threshold=threshold
    )
    report.dropped = len(dropped)
    report.new_predicates = sorted({f"{c}/{p}" for c, p, _ in new_predicates})
    log(f"[verify] {len(facts)} факт(ов) прошли порог, {len(dropped)} отброшено, {len(report.new_predicates)} новых предикатов")

    existing = store.load_facts(vertical, entity)
    merged, w1 = merge.merge_facts(existing, facts)
    corrections = store.load_corrections(vertical, entity)
    final, w2 = merge.apply_corrections(merged, corrections, vertical=vertical)
    report.warnings = normalize_warnings + w1 + w2

    active = [f for f in final if f.status == FL.FactStatus.ACTIVE]
    report.merged_active = len(active)
    report.merged_conflicted = sum(1 for f in final if f.status == FL.FactStatus.CONFLICTED)

    # факт мог пройти порог на прошлом прогоне (лежит в facts.jsonl) и не набрать
    # консенсус на этом — не показываем его в снимке dropped, чтобы не было
    # видимости, будто он одновременно и в библиотеке, и отброшен.
    kept_ids = {f.id for f in final}
    dropped = [d for d in dropped if d.id not in kept_ids]
    report.dropped = len(dropped)

    if not dry_run:
        store.write_facts(vertical, entity, final)
        store.write_dropped(vertical, entity, dropped)
        store.write_sources(vertical, entity, docs)
        up = store.merge_unmapped_predicates(vertical, new_predicates)
        xlsx_io.export_xlsx(vertical, entity, final)
        log(f"[write] {store.facts_path(vertical, entity)}  (+ facts.xlsx"
            + (f", {up.name}" if up else "") + ")")

    for w in report.warnings:
        log(f"[warn] {w}")

    return report, final
