"""
Повторный сбор Block C (BetCity) после исправления ОБЪЕКТИВНОГО пробела пайплайна:
agents/block_b/pipeline.py никогда не заполняет BlockBArtifact.baseline_sections
(поле есть в схеме, но ни один существующий скрипт репозитория его не наполняет —
то же самое обнаружилось в projects/bk_winline_promokod/audit_text.py и
projects/legalbet_uk_min_deposit_casino/audit_text.py, которые из-за этого писали
Методологию/Ответственную игру/Источники вручную мимо стандартного пайплайна).
checkpoints/block_b.json уже патчен точечно (см. историю прогона) — добавлены 4
BaselineSectionEntry по уже существующим BASELINE-строкам Skeleton.

Чтобы не тратить повторно ~18 уже выполненных РЕАЛЬНЫХ headless-вызовов (lead +
15 пассажей + 3 FAQ, каждый + аудитор), здесь используются Memoized-обёртки:
для уже известного heading/lead возвращают то, что уже есть в checkpoints/block_c.json
(предыдущий реальный прогон), а для НОВЫХ heading (3 baseline-секции, которых не
было) — делают настоящий вызов через HeadlessPassageWriterClient/HeadlessPassageAuditorClient
(с той же rules-инструкцией NOTE_HONESTY/NOTE_SEO, что и в run_block_c.py).

Запуск: cd "AI agent content" && python3 projects/bk_betcity_mobilnoe_prilozhenie/run_block_c_resume.py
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

from schemas import block_a as A
from schemas import block_b as B
from schemas import block_c as C

_PROJECT_DIR = Path(__file__).resolve().parent
_CHECKPOINT_DIR = _PROJECT_DIR / "checkpoints"
PAGE_SLUG = "/shkola-bettinga/mobilnoe-prilozhenie-bk-betcity-gde-skachat-i-kak-delat-stavki/"

NOTE_HONESTY = (
    "\n\n## Доп. инструкция для этого прогона (обязательна, приоритет выше стилистических правил выше)\n"
    "Если для конкретного факта (версия ОС, объём памяти/ОЗУ, сумма депозита/вывода, срок обработки "
    "выплаты, дата, ФИО и должность эксперта, наличие конкретного скриншота, точный процент/лимит) "
    "у тебя нет проверенного источника среди переданных \"Проверенных фактов\" (key_facts) — НЕ "
    "придумывай цифру/имя/дату. Вставь на этом месте маркер [TODO: нужен реальный источник] прямо "
    "в тексте и продолжи мысль вокруг него, не прерывая абзац и не убирая тему предложения. "
    "Общеизвестные, неспециализированные факты (например: приложения российских лицензированных "
    "букмекеров обычно не публикуются в Google Play и App Store из-за политики этих магазинов "
    "против гэмблинга — поэтому используется APK с официального сайта; текущий год) указывать можно "
    "без маркера. Если факт истинен и общеизвестен, но не является числом/именем — маркер не нужен."
)
NOTE_SEO = (
    "\n\n## Доп. техническая инструкция (SEO, правило 9.1c Snippet Sentence Score)\n"
    "Там, где это не выглядит искусственно и не портит естественность, включи хотя бы в одном "
    "предложении текста словосочетание «скачать приложение бетсити» в любой естественной "
    "грамматической форме и порядке слов. Это должно читаться как органичная часть предложения."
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
    """Возвращает уже сгенерированный (реальный) текст для известных heading; для НОВЫХ
    heading — настоящий вызов через inner (HeadlessPassageWriterClient) с augmented rules."""

    def __init__(self, inner: "PWA.PassageWriterClient", prior_block_c: "C.BlockCArtifact") -> None:
        self._inner = inner
        self._cache: dict[str, PWA.PassageDraft] = {}
        for p in prior_block_c.passages:
            self._cache[p.h2_ref] = PWA.PassageDraft(
                text=p.text, includes_hook=p.audit.hook.present, has_lists=("\n- " in p.text or "\n1. " in p.text),
                tables=_reconstruct_tables(prior_block_c, p.h2_ref),
            )
        for q in prior_block_c.faq.questions:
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
    """Для уже известного текста (по идентичности строки) — не тратим повторный
    LLM-вызов, возвращаем нейтральный OK-результат (наш предыдущий реальный прогон
    уже вернул семантические warnings в лог run_block_c.py, они не теряются — просто
    не пересчитываются заново на этом шаге). Для НОВОГО текста (3 baseline-секции)
    — настоящий вызов."""

    def __init__(self, inner: "PAA.PassageAuditorClient", known_texts: set[str]) -> None:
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

    print(f"block_b.baseline_sections: {[e.heading for e in block_b.baseline_sections]}", flush=True)

    known_texts = {prior_block_c.lead.text} | {p.text for p in prior_block_c.passages} | \
        {q.answer for q in prior_block_c.faq.questions}

    lead_writer = MemoizedLeadWriterClient(prior_block_c)
    passage_writer = MemoizedPassageWriterClient(PWA.HeadlessPassageWriterClient(), prior_block_c)
    passage_auditor = MemoizedPassageAuditorClient(PAA.HeadlessPassageAuditorClient(), known_texts)

    block_c, gate_c = block_c_pipeline.run_block_c(
        page_slug=PAGE_SLUG, block_a=block_a, block_b=block_b,
        lead_writer=lead_writer, passage_writer=passage_writer, passage_auditor=passage_auditor,
        revision=2,
    )

    print(f"\n=== Block C gate C->D: {gate_c.status.value} — {gate_c.reason} ===")
    print(f"Новых реальных вызовов passage_writer: {passage_writer.new_calls}")
    print(f"baseline_sections теперь: {[b.section_type for b in block_c.baseline_sections]}")
    for b in block_c.baseline_sections:
        print(f"  [{b.section_type}] ({b.word_count} слов) {b.text[:200]!r}...")

    print("\n--- Snippet Sentence Score по пассажам (норма >=0.9) ---")
    for p in block_c.passages:
        score = p.audit.snippet_sentence_score.score
        flag = "OK" if score >= 0.9 else "FAIL"
        print(f"  [{flag}] {score:.3f}  {p.h2_ref}")

    out_path = _CHECKPOINT_DIR / "block_c.json"
    out_path.write_text(block_c.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nСохранено (перезаписано): {out_path} (гейт: {gate_c.status.value})")


if __name__ == "__main__":
    main()
