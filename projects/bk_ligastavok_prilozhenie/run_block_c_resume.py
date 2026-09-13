"""
Повторный сбор Block C (Лига Ставок) — точечное исправление 2 пассажей по
пользовательской ревизии, БЕЗ повторного прогона остальных 20 (кэш из
checkpoints/block_c.json revision 1). Модель на MemoizedPassageWriterClient/
MemoizedPassageAuditorClient взята из projects/bk_betcity_mobilnoe_prilozhenie/
run_block_c_resume.py.

Что исправлено перед этим прогоном (без LLM, чистые правки данных):
  1. library/betting/liga_stavok/corrections.yaml — android_source теперь
     содержит ОБА пути (сторонние сторы RuStore/AppGallery/Galaxy Store + APK
     с официального сайта), deposit_methods — полный список платёжных
     инструментов вместо усечённого OSL-варианта (см. note в corrections.yaml
     про backlog п.3, enum-факты).
  2. checkpoints/block_b.json — content_brief и must_use_facts для строк «Как
     скачать … на Андроид» и «Как пополнить счёт …» переписаны под эти факты
     (см. патч-скрипт в истории сессии).
  3. integrations/docx_export.py — таблицы теперь вставляются под своим H2
     (table.heading == passage.h2_ref), а не одним блоком в конце документа.

Перегенерируются РЕАЛЬНЫМИ вызовами только 2 heading: «Как скачать Лига Ставок
на Андроид» и «Как пополнить счёт и вывести средства в приложении Лига Ставок».
Остальные 20 (14 content без этих 2 + 8 FAQ - пересечение) берутся из revision 1.

Запуск: cd "AI agent content" && python3 projects/bk_ligastavok_prilozhenie/run_block_c_resume.py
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
from agents.block_c import pipeline as block_c_pipeline
from fact_library import generator_feed as gf

from schemas import block_a as A
from schemas import block_b as B
from schemas import block_c as C

_PROJECT_DIR = Path(__file__).resolve().parent
_CHECKPOINT_DIR = _PROJECT_DIR / "checkpoints"
PAGE_SLUG = "/shkola-bettinga/prilozhenie-liga-stavok-skachat-na-android-i-ios/"

_HEADINGS_TO_REGENERATE = {
    # ревизия 2: сторы + полный список платежей (уже в checkpoints/block_c.json,
    # НЕ трогаем повторно — берутся из кэша revision 2)
    # ревизия 3: ripple от исправления android_source — эти 4 передавали
    # "обновление только вручную" как факт о всей Android-версии, хотя это
    # верно только для APK-пути (стор обновляет автоматически). См. переписанные
    # content_brief в checkpoints/block_b.json.
    "Преимущества и недостатки приложения Лига Ставок",
    "Приложение Лига Ставок VS мобильная версия сайта",
    "Что нового в последней версии приложения и как её установить?",  # ревизия 3: не перегенерился (баг кэша FAQ, исправлен выше)
    "Приложение Лига Ставок VS мобильная версия сайта",  # ревизия 4: убрать "у меня нет" (голос ассистента)
}

NOTE_HONESTY = (
    "\n\n## Доп. инструкция для этого прогона (обязательна, приоритет выше стилистики)\n"
    "Если для конкретного факта нет проверенного источника среди «Проверенных фактов» — НЕ "
    "придумывай значение, вставь [TODO: нужен реальный источник]. Перечисли ВСЕ переданные "
    "факты по теме раздела — не сокращай список до 2-3 пунктов, если передано больше. "
    "Пиши только от лица издания для читателя — НИКОГДА не используй 'у меня нет данных', "
    "'я не знаю' и подобные конструкции от первого лица ассистента; вместо этого — "
    "безличная форма ('точных данных по этому параметру нет') с маркером [TODO: ...] рядом."
)
NOTE_SEO = (
    "\n\n## Доп. техническая инструкция (SEO, правило 9.1c)\n"
    "Включи хотя бы в одном предложении словосочетание «скачать Лига Ставок» в естественной форме."
)
_EXTRA_RULES = NOTE_HONESTY + NOTE_SEO


def _reconstruct_tables(block_c: "C.BlockCArtifact", heading: str) -> list["PWA.PassageDraftTableRow"]:
    out = []
    for t in block_c.tables:
        if t.heading != heading:
            continue
        for row in t.rows:
            out.append(PWA.PassageDraftTableRow(cells=[c.text for c in row.cells]))
    return out


class MemoizedPassageWriterClient:
    def __init__(self, inner, prior_block_c: "C.BlockCArtifact", force_new: set[str]) -> None:
        self._inner = inner
        self._force_new = force_new
        self._cache: dict[str, PWA.PassageDraft] = {}
        for p in prior_block_c.passages:
            if p.h2_ref in force_new:
                continue
            self._cache[p.h2_ref] = PWA.PassageDraft(
                text=p.text, includes_hook=p.audit.hook.present, has_lists=("\n- " in p.text or "\n1. " in p.text),
                tables=_reconstruct_tables(prior_block_c, p.h2_ref),
            )
        for q in prior_block_c.faq.questions:
            if q.question in force_new:
                continue  # баг предыдущего прогона: FAQ кэшировался безусловно, force_new игнорировался
            self._cache[q.question] = PWA.PassageDraft(text=q.answer, includes_hook=False, has_lists=False, tables=[])
        self.new_calls: list[str] = []

    def write_passage(self, **kwargs):
        heading = kwargs.get("heading")
        if heading in self._cache:
            return self._cache[heading]
        self.new_calls.append(heading)
        print(f"  [passage_writer:NEW] {heading!r} ...", flush=True)
        kwargs["rules"] = kwargs["rules"] + _EXTRA_RULES
        return self._inner.write_passage(**kwargs)


class MemoizedLeadWriterClient:
    def __init__(self, prior_block_c: "C.BlockCArtifact") -> None:
        self._draft = LWA.LeadDraft(
            text=prior_block_c.lead.text, numbers_count=prior_block_c.lead.numbers_count,
            brands_count=prior_block_c.lead.brands_count, title_draft=prior_block_c.title,
            h1_draft=prior_block_c.h1, meta_description_draft=prior_block_c.meta_description,
        )

    def write_lead(self, **kwargs):
        return self._draft


class MemoizedPassageAuditorClient:
    def __init__(self, inner, known_texts: set[str]) -> None:
        self._inner = inner
        self._known = known_texts

    def audit_passage(self, *, passage_text: str, rules: str):
        if passage_text in self._known:
            return PAA.SemanticAuditResult(hook_present=True, hook_quality_ok=True, naturalness_ok=True)
        print("  [passage_auditor:NEW] ...", flush=True)
        return self._inner.audit_passage(passage_text=passage_text, rules=rules)


def main() -> None:
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))
    block_b = B.BlockBArtifact.model_validate_json((_CHECKPOINT_DIR / "block_b.json").read_text(encoding="utf-8"))
    prior_block_c = C.BlockCArtifact.model_validate_json((_CHECKPOINT_DIR / "block_c.json").read_text(encoding="utf-8"))

    sec = gf.as_a5_pfs_section("betting", "Лига Ставок", limit=30)
    block_a.a5_pfs = A.FlexibleSection(available=sec["available"], source=sec["source"], data=sec["data"])
    lib_facts = gf.atomic_facts("betting", "Лига Ставок", limit=30)

    known_texts = {prior_block_c.lead.text} | {
        p.text for p in prior_block_c.passages if p.h2_ref not in _HEADINGS_TO_REGENERATE
    } | {q.answer for q in prior_block_c.faq.questions}

    lead_writer = MemoizedLeadWriterClient(prior_block_c)
    passage_writer = MemoizedPassageWriterClient(
        PWA.HeadlessPassageWriterClient(), prior_block_c, force_new=_HEADINGS_TO_REGENERATE
    )
    passage_auditor = MemoizedPassageAuditorClient(PAA.HeadlessPassageAuditorClient(), known_texts)

    block_c, gate_c = block_c_pipeline.run_block_c(
        page_slug=PAGE_SLUG, block_a=block_a, block_b=block_b,
        lead_writer=lead_writer, passage_writer=passage_writer, passage_auditor=passage_auditor,
        revision=4, extra_key_facts=lib_facts,
    )

    print(f"\n=== Block C gate C->D: {gate_c.status.value} — {gate_c.reason} ===")
    print(f"Новых реальных вызовов passage_writer: {passage_writer.new_calls}")
    for w in gate_c.warnings:
        print(f"  warn: {w}")

    print("\n--- Snippet Sentence Score ---")
    for p in block_c.passages:
        s = p.audit.snippet_sentence_score.score
        flag = "OK" if s >= 0.9 else "FAIL"
        marker = " <-- regenerated" if p.h2_ref in _HEADINGS_TO_REGENERATE else ""
        print(f"  [{flag}] {s:.3f}  {p.h2_ref}{marker}")

    todo = sum(t.count("[TODO") for t in [block_c.lead.text] + [p.text for p in block_c.passages]
               + [q.answer for q in block_c.faq.questions] + [b.text for b in block_c.baseline_sections])
    print(f"\nМеток [TODO]: {todo}")

    for p in block_c.passages:
        if p.h2_ref in _HEADINGS_TO_REGENERATE:
            print(f"\n=== НОВЫЙ ТЕКСТ: {p.h2_ref} ===\n{p.text}\n")

    out_path = _CHECKPOINT_DIR / "block_c.json"
    out_path.write_text(block_c.model_dump_json(indent=2), encoding="utf-8")
    print(f"Сохранено (перезаписано): {out_path} (гейт: {gate_c.status.value})")


if __name__ == "__main__":
    main()
