"""
fact_library/ — извлечение и накопление проверенных фактов конкурентов по нише.

Слой поверх Блока A: конкурентные страницы (.html/.mhtml/.docx/.txt) один раз
разбираются на атомарные факты, факты верифицируются консенсусом источников и
складываются в library/<vertical>/<entity>/facts.jsonl, откуда их берут
a5_pfs / a6_csm (Блок A) и hallucination_audit.py (Блок D) — вместо повторного
скана body_text конкурентов на каждом проекте-странице.

Конвейер (fact_library/build.py):
    ingest    (код)         .html/.mhtml/.docx/.txt -> CleanDoc (текст без nav/footer)
    extract   (LLM, 1/док)  CleanDoc -> RawFact[]  (extractor_agent.py)
    normalize (код)         единицы + маппинг predicate на taxonomy.yaml
    verify    (код)         консенсус доменов + официальный домен -> VerifiedSource, конфликты
    merge     (код)         идемпотентно в facts.jsonl + corrections.yaml (locked, DELETED)

Канон — плоские файлы (правишь руками, коммитишь, ревьюишь). SQLite-индекс —
опционально сверху (fact_library/store.py: build_sqlite_index), пересобираемый.
"""
