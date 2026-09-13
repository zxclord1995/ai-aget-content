"""
Block C для /shkola-bettinga/prilozhenie-liga-stavok-skachat-na-android-i-ios/
(Лига Ставок, мобильное приложение) — РЕАЛЬНАЯ генерация текста через headless
Claude (lead_writer, passage_writer по 1 вызову на секцию, passage_auditor).

Ключевое отличие от прогона BetCity: в пул key_facts домешиваются АТОМАРНЫЕ факты
фактовой библиотеки (fact_library.generator_feed.atomic_facts) — форма
«ярлык: значение», не готовые предложения. См. также замену a5_pfs на факты
библиотеки (pfs_builder здесь выдал промокоды сторонних БК).

ИЗВЕСТНОЕ ОГРАНИЧЕНИЕ (документируется, не патчится): гейт B->C — FAILED по V2
(ось 'андроид', impr 20%, competitor_coverage 3/8 -> класс GLOBAL_TOPIC по
правилу 1.4h -> «растворить в H1/LEAD»). V1 запрещает GLOBAL_TOPIC на H2, а V2
требует для неё точку входа в Skeleton — у высокочастотной GLOBAL_TOPIC-оси нет
согласованного слота в валидаторах V1/V2. Skeleton структурно корректен (следует
клиентскому ТЗ, V1/V3 чисты, V4 в норме кроме niche_differentiator_count=0).
Прецедент — прогон BetCity, где B->C тоже FAILED (V4) и работа продолжилась с
фиксацией в отчёте.

Запуск: cd "AI agent content" && python3 projects/bk_ligastavok_prilozhenie/run_block_c.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_c import lead_writer_agent as LWA
from agents.block_c import passage_writer_agent as PWA
from agents.block_c import passage_auditor_agent as PAA
from agents.block_c import competitor_coverage_agent as CCA
from agents.block_c import pipeline as block_c_pipeline
from fact_library import generator_feed as gf

from schemas import block_a as A
from schemas import block_b as B

_PROJECT_DIR = Path(__file__).resolve().parent
_CHECKPOINT_DIR = _PROJECT_DIR / "checkpoints"
PAGE_SLUG = "/shkola-bettinga/prilozhenie-liga-stavok-skachat-na-android-i-ios/"

NOTE_HONESTY = (
    "\n\n## Доп. инструкция для этого прогона (обязательна, приоритет выше стилистики)\n"
    "Если для конкретного факта (версия ОС, объём памяти/ОЗУ, размер файла, сумма депозита/вывода, "
    "срок выплаты, дата, ФИО эксперта, точный процент/лимит) нет проверенного источника среди "
    "переданных «Проверенных фактов» — НЕ придумывай значение. Вставь [TODO: нужен реальный "
    "источник] прямо в тексте и продолжи мысль. Общеизвестное (приложения лицензированных БК РФ "
    "недоступны в Google Play из-за политики магазина; текущий год) — без маркера."
)
NOTE_SEO = (
    "\n\n## Доп. техническая инструкция (SEO, правило 9.1c)\n"
    "Там, где это не выглядит искусственно, включи хотя бы в одном предложении раздела "
    "словосочетание «скачать Лига Ставок» в любой естественной форме (напр. «скачать приложение "
    "Лига Ставок», «после того как вы скачали Лига Ставок»)."
)
_EXTRA_RULES = NOTE_HONESTY + NOTE_SEO


class _RulesAugmentingLeadWriterClient:
    def __init__(self, inner): self._inner = inner
    def write_lead(self, **kw):
        kw["rules"] = kw["rules"] + _EXTRA_RULES
        return self._inner.write_lead(**kw)


class _RulesAugmentingPassageWriterClient:
    def __init__(self, inner): self._inner = inner; self.calls = []
    def write_passage(self, **kw):
        self.calls.append(kw.get("heading", "?"))
        print(f"  [passage_writer] {kw.get('heading')!r} ...", flush=True)
        kw["rules"] = kw["rules"] + _EXTRA_RULES
        return self._inner.write_passage(**kw)


def main() -> None:
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))
    block_b = B.BlockBArtifact.model_validate_json((_CHECKPOINT_DIR / "block_b.json").read_text(encoding="utf-8"))

    sec = gf.as_a5_pfs_section("betting", "Лига Ставок", limit=30)
    block_a.a5_pfs = A.FlexibleSection(available=sec["available"], source=sec["source"], data=sec["data"])

    lib_facts = gf.atomic_facts("betting", "Лига Ставок", limit=30)
    print(f"=== Block C (Лига Ставок): headless Claude + {len(lib_facts)} атомарных фактов библиотеки ===", flush=True)
    for f in lib_facts:
        print(f"  fact: {f}")

    lead_writer = _RulesAugmentingLeadWriterClient(LWA.HeadlessLeadWriterClient())
    passage_writer = _RulesAugmentingPassageWriterClient(PWA.HeadlessPassageWriterClient())
    passage_auditor = PAA.HeadlessPassageAuditorClient()

    block_c, gate_c = block_c_pipeline.run_block_c(
        page_slug=PAGE_SLUG, block_a=block_a, block_b=block_b,
        lead_writer=lead_writer, passage_writer=passage_writer, passage_auditor=passage_auditor,
        revision=1, extra_key_facts=lib_facts,
        coverage_analyst=CCA.HeadlessCompetitorCoverageClient(),
    )

    print(f"\n=== Block C gate C->D: {gate_c.status.value} — {gate_c.reason} ===")
    for w in gate_c.warnings:
        print(f"  warn: {w}")

    print(f"\nTitle ({len(block_c.title)}): {block_c.title!r}")
    print(f"Meta ({len(block_c.meta_description)}): {block_c.meta_description!r}")
    print(f"H1: {block_c.h1!r}")
    print(f"Lead: {block_c.lead.text!r}")
    print(f"\nПассажей: {len(block_c.passages)}, FAQ: {len(block_c.faq.questions)}, "
          f"baseline: {len(block_c.baseline_sections)}, таблиц: {len(block_c.tables)}")

    print("\n--- Snippet Sentence Score (норма >=0.9) ---")
    for p in block_c.passages:
        s = p.audit.snippet_sentence_score.score
        print(f"  [{'OK' if s >= 0.9 else 'FAIL'}] {s:.3f}  {p.h2_ref}")

    total = len(block_c.lead.text) + sum(len(p.text) for p in block_c.passages) + \
        sum(len(q.answer) for q in block_c.faq.questions) + sum(len(b.text) for b in block_c.baseline_sections)
    todo = sum(t.count("[TODO") for t in [block_c.lead.text] + [p.text for p in block_c.passages]
               + [q.answer for q in block_c.faq.questions] + [b.text for b in block_c.baseline_sections])
    print(f"\nОбъём текста: ~{total} символов | меток [TODO]: {todo}")

    out_path = _CHECKPOINT_DIR / "block_c.json"
    out_path.write_text(block_c.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nСохранено: {out_path} (гейт: {gate_c.status.value})")


if __name__ == "__main__":
    main()
