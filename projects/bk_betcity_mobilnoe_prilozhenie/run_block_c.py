"""
Block C для /shkola-bettinga/mobilnoe-prilozhenie-bk-betcity-gde-skachat-i-kak-delat-stavki/
(BetCity, мобильное приложение) — РЕАЛЬНАЯ генерация текста через headless Claude
(agents/headless_claude.py, `claude -p`), а не StubXxxClient: lead_writer,
passage_writer (по 1 вызову на каждый content-H2/H3 + FAQ + baseline-секцию),
passage_auditor (отдельный вызов без общего контекста, ТЗ 2.4).

Два тонких wrapper-клиента ниже (_RulesAugmenting*) НЕ трогают ни один файл в
agents/ и не меняют протокол/сигнатуру — они дописывают в конец system-prompt
(`rules`, который в любом случае целиком передаётся в `claude -p --system-prompt`)
два дополнения, специфичных для ЭТОГО прогона:

  1. NOTE_HONESTY — прямое требование пользователя: там, где для конкретного
     факта (версия ОС, объём памяти, сумма депозита/вывода, срок, имя эксперта,
     скрин) нет проверенного источника среди key_facts (a5_pfs у BetCity
     недоступен — нет SERP/официального домена в подсветках, см. run_block_a.py),
     модель обязана вставить [TODO: нужен реальный источник] вместо выдумывания
     цифры, а не молчать об этом или галлюцинировать правдоподобное число.
  2. NOTE_SEO — техническая, не авторская инструкция: естественно включить
     словосочетание "скачать приложение бетсити" хотя бы в одном предложении —
     это единственный практичный способ пройти countable-гейт C->D (Snippet
     Sentence Score >= 0.9, правило 9.1c) для H2 БЕЗ gsc_axis_ref (большинство:
     axis_keywords для них не заданы, поэтому counters.py считает score против
     query_words = target_query.split() = ['скачать','приложение','бетсити'] —
     все три слова должны встретиться в одном предложении хотя бы раз). Без
     этой инструкции у разделов вроде "Функционал приложения" или "Ответственная
     игра" эта тройка слов появится в одном предложении почти случайно.

Известное ограничение (см. также run_block_a.py/run_block_b.py): даже с этой
инструкцией пара baseline-секций (Ответственная игра, Источники) тематически
далеки от "скачать приложение бетсити" и НЕ гарантированно проходят порог 0.9 —
это фиксируется в финальном отчёте, а не скрывается путём правки counters.py/gates.py.

Запуск: cd "AI agent content" && python3 projects/bk_betcity_mobilnoe_prilozhenie/run_block_c.py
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

from schemas import block_a as A
from schemas import block_b as B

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
    "грамматической форме и порядке слов (например: «скачать и установить приложение бетсити», "
    "«скачивание приложения бетсити», «после того как вы скачали приложение бетсити»). Это должно "
    "читаться как органичная часть предложения по теме конкретного раздела, а не вставка."
)

_EXTRA_RULES = NOTE_HONESTY + NOTE_SEO


class _RulesAugmentingLeadWriterClient:
    """Оборачивает LeadWriterClient, дописывая _EXTRA_RULES в system prompt перед реальным вызовом."""

    def __init__(self, inner: "LWA.LeadWriterClient") -> None:
        self._inner = inner

    def write_lead(self, **kwargs):
        kwargs["rules"] = kwargs["rules"] + _EXTRA_RULES
        return self._inner.write_lead(**kwargs)


class _RulesAugmentingPassageWriterClient:
    """Оборачивает PassageWriterClient той же логикой."""

    def __init__(self, inner: "PWA.PassageWriterClient") -> None:
        self._inner = inner
        self.calls: list[str] = []

    def write_passage(self, **kwargs):
        self.calls.append(kwargs.get("heading", "?"))
        print(f"  [passage_writer] {kwargs.get('heading')!r} ...", flush=True)
        kwargs["rules"] = kwargs["rules"] + _EXTRA_RULES
        return self._inner.write_passage(**kwargs)


def main() -> None:
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))
    block_b = B.BlockBArtifact.model_validate_json((_CHECKPOINT_DIR / "block_b.json").read_text(encoding="utf-8"))

    print("=== Block C (BetCity): РЕАЛЬНАЯ генерация через headless Claude (`claude -p`) ===", flush=True)
    print(f"Content-строк: {sum(1 for r in block_b.skeleton if r.role == B.SkeletonSectionRole.CONTENT)}, "
          f"baseline-строк: {sum(1 for r in block_b.skeleton if r.role == B.SkeletonSectionRole.BASELINE)}", flush=True)

    lead_writer = _RulesAugmentingLeadWriterClient(LWA.HeadlessLeadWriterClient())
    passage_writer = _RulesAugmentingPassageWriterClient(PWA.HeadlessPassageWriterClient())
    passage_auditor = PAA.HeadlessPassageAuditorClient()

    block_c, gate_c = block_c_pipeline.run_block_c(
        page_slug=PAGE_SLUG, block_a=block_a, block_b=block_b,
        lead_writer=lead_writer, passage_writer=passage_writer, passage_auditor=passage_auditor,
        revision=1,
        coverage_analyst=CCA.HeadlessCompetitorCoverageClient(),
    )

    print(f"\n=== Block C gate C->D: {gate_c.status.value} — {gate_c.reason} ===")
    if gate_c.warnings:
        print("Предупреждения (семантический аудит):")
        for w in gate_c.warnings:
            print(f"  - {w}")

    print(f"\nTitle ({len(block_c.title)} симв.): {block_c.title!r}")
    print(f"Meta ({len(block_c.meta_description)} симв.): {block_c.meta_description!r}")
    print(f"H1: {block_c.h1!r}")
    print(f"Lead: {block_c.lead.text!r}")
    print(f"\nПассажей: {len(block_c.passages)}, FAQ: {len(block_c.faq.questions)}, "
          f"baseline: {len(block_c.baseline_sections)}, таблиц: {len(block_c.tables)}")

    print("\n--- Snippet Sentence Score по пассажам (норма >=0.9) ---")
    for p in block_c.passages:
        score = p.audit.snippet_sentence_score.score
        flag = "OK" if score >= 0.9 else "FAIL"
        print(f"  [{flag}] {score:.3f}  {p.h2_ref}")

    total_chars = len(block_c.lead.text) + sum(len(p.text) for p in block_c.passages) + \
        sum(len(q.answer) for q in block_c.faq.questions) + sum(len(b.text) for b in block_c.baseline_sections)
    print(f"\nПримерный объём (только текст пассажей, без title/H1/меты): {total_chars} символов")

    todo_count = sum(
        text.count("[TODO")
        for text in [block_c.lead.text] + [p.text for p in block_c.passages]
        + [q.answer for q in block_c.faq.questions] + [b.text for b in block_c.baseline_sections]
    )
    print(f"Меток [TODO: нужен реальный источник]: {todo_count}")

    out_path = _CHECKPOINT_DIR / "block_c.json"
    out_path.write_text(block_c.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nСохранено: {out_path} (гейт: {gate_c.status.value})")


if __name__ == "__main__":
    main()
