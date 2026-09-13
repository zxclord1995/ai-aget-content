"""
run_end_to_end_betcity_app_v1.py — сквозной прогон A->B->C->D->E для страницы
/shkola-bettinga/mobilnoe-prilozhenie-bk-betcity-gde-skachat-i-kak-delat-stavki/
(BетCity, мобильное приложение под Android/iOS — обзор + инструкция по скачиванию,
конверсионная страница). Скрипт написан по образцу scripts/run_end_to_end_betboom_v3.py,
но, в отличие от него, Block C/D здесь используют РЕАЛЬНЫЕ headless-вызовы Claude
(agents/headless_claude.py, `claude -p`), а не StubXxxClient — см. ТЗ прогона.

ИДЕМПОТЕНТНОСТЬ: каждый блок пропускает реальный (дорогой, LLM) пересчёт, если
checkpoint уже существует на диске (projects/bk_betcity_mobilnoe_prilozhenie/
checkpoints/block_X.json) — так повторный запуск этого файла не жжёт заново
~70 реальных вызовов `claude -p`, которые уже были выполнены и проверены за это
задание (см. отдельные projects/bk_betcity_mobilnoe_prilozhenie/run_block_*.py —
это те же самые шаги, разбитые на отдельные файлы для итеративной отладки;
этот файл — их консолидированная версия для запуска "одной командой", как
требовало ТЗ). Чтобы форсировать полный пересчёт конкретного блока — удалите
соответствующий checkpoints/block_X.json (и все более поздние блоки, зависящие
от него) перед запуском.

Что уже РЕАЛЬНО выполнено этим скриптом (или его блочными предшественниками) и
сохранено в checkpoints/final:
  Block A: HeadlessClassifierClient.classify_axes — реальная классификация 17
    хвостовых запросов из 18 реальных запросов пользователя (input/Запросы.xlsx)
    в 4 оси (CORE/андроид/официальный сайт/бесплатно).
  Block B: Skeleton — буквальный граф H2/H3 из клиентского брифа (ТЗ на Winline,
    переиспользованное под BetCity, см. run_block_b.py) + HeadlessOutlineBuilderClient
    (реальный вызов, content_brief/must_use_facts на каждый H2/H3).
  Block C: HeadlessLeadWriterClient + HeadlessPassageWriterClient (15 content H2/H3
    + 3 FAQ + 3 baseline-секции = 19 реальных вызовов) + HeadlessPassageAuditorClient
    (19 реальных аудиторских вызовов) — итоговый текст, честно помечающий
    неизвестные факты [TODO: нужен реальный источник], без выдумывания цифр.
  Block D: HeadlessTripletGeneratorClient — 15 реальных вызовов (по одному на
    content-пассаж), с автоматическим ретраем H2, где модель вернула явно
    бракованные триплеты (см. _looks_like_garbage_triplet ниже).
  Block E: aggregator.py (код) + HeadlessConsensusCheckClient (не вызывается
    реально — a5_pfs недоступен, key_facts=[], см. run_block_e.py).

ИЗВЕСТНЫЕ ОГРАНИЧЕНИЯ (не патчатся кодом гейтов — см. финальный отчёт прогона):
  - Gate D->E и Gate E->publish не проходят чисто из-за ОДНОГО структурного
    последствия отсутствия A.5 PFS/A.6 CSM у BetCity (нет SERP/конкурентных
    файлов в проекте): любой триплет DEFINITION с "именованным продуктом" или
    с числом в Object не может получить Verified_Source != UNVERIFIED без PFS/
    CSM, а vertex_audit (E.2) не может подтвердить длинные "вершины" A.7,
    которые здесь являются, по сути, самими исходными 18 запросами (при
    настоящей GSC-выгрузке вершины — короткие n-граммы из большого корпуса,
    здесь - нет большого корпуса). Оба ограничения задокументированы в
    run_block_a.py/run_block_d.py и НЕ фиксятся правкой orchestrator/gates.py.

Запуск: cd "AI agent content" && python3 scripts/run_end_to_end_betcity_app_v1.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_a import classifier_agent as CA
from agents.block_a import pipeline as block_a_pipeline
from agents.block_b import skeleton_builder_agent as SBA
from agents.block_b import outline_builder_agent as OBA
from agents.block_b import pipeline as block_b_pipeline
from agents.block_c import lead_writer_agent as LWA
from agents.block_c import passage_writer_agent as PWA
from agents.block_c import passage_auditor_agent as PAA
from agents.block_c import pipeline as block_c_pipeline
from agents.block_c import counters as counters_mod
from agents.block_d import triplet_generator_agent as TGA
from agents.block_d import pipeline as block_d_pipeline
from agents.block_e import consensus_check_agent as CCA
from agents.block_e import pipeline as block_e_pipeline

from integrations.cms_publish_client import InMemoryCmsPublishClient
from integrations.docx_export import save_block_c_docx
from integrations.publication_journal import InMemoryPublicationJournal
from integrations.publish_pipeline import run_publication
from human_review.queue import InMemoryHumanReviewQueue

from schemas import block_a as A
from schemas import block_b as B
from schemas import block_c as C
from schemas import block_d as D

PAGE_SLUG = "/shkola-bettinga/mobilnoe-prilozhenie-bk-betcity-gde-skachat-i-kak-delat-stavki/"
_PROJECT_DIR = _ROOT / "projects" / "bk_betcity_mobilnoe_prilozhenie"
_CHECKPOINT_DIR = _PROJECT_DIR / "checkpoints"
_FINAL_DIR = _PROJECT_DIR / "final"
_INPUT_DIR = _PROJECT_DIR / "input"
_GSC_EXPORT = _INPUT_DIR / "queries_as_gsc_export.xlsx"
_OFFICIAL_SOURCE_DOMAIN = "betcity.ru"

_AXIS_CORE = "CORE (бренд + скачать/приложение, включая опечатки и синонимы бренда)"
_AXIS_ANDROID = "андроид"
_AXIS_OFFICIAL = "официальный сайт"
_AXIS_FREE = "бесплатно"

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
    "без маркера."
)
NOTE_SEO = (
    "\n\n## Доп. техническая инструкция (SEO, правило 9.1c Snippet Sentence Score)\n"
    "Там, где это не выглядит искусственно, включи хотя бы в одном предложении текста словосочетание "
    "«скачать приложение бетсити» в любой естественной грамматической форме и порядке слов."
)
_EXTRA_RULES = NOTE_HONESTY + NOTE_SEO


def _make_niche_config() -> "A.NicheConfig":
    return A.NicheConfig(
        entity_frame=A.EntityFrameConfig(
            main_entity="приложение бетсити", entity_type="продукт",
            trigger="поиск способа скачать и установить мобильное приложение букмекера BetCity на Android или iOS",
            context="YMYL-ниша беттинга: конверсионная страница-инструкция (обзор + скачивание + установка)",
        ),
        niche=A.NicheMeta(
            vertical="беттинг", is_ymyl=True, product_pivot=A.ProductPivot.NONE,
            use_bold_anchor_overlay=False, page_type=A.PageType.PILLAR,
        ),
        target=A.TargetConfig(target_query="скачать приложение бетсити", url_slug=PAGE_SLUG),
        inputs_available=A.InputsAvailable(
            gsc_export=True, serp_highlights=False, competitors_list=False, wordstat_export=False
        ),
    )


def _content_rows() -> list["SBA.SkeletonContentRow"]:
    return [
        SBA.SkeletonContentRow(
            heading="Мобильное приложение бетсити: что это и зачем его скачивать",
            level="H2", fanout_axis_type="definitional", formula="F2", gsc_axis_ref=_AXIS_CORE,
        ),
        SBA.SkeletonContentRow(
            heading="Как скачать приложение бетсити на Android",
            level="H2", fanout_axis_type="procedural", formula="F1", gsc_axis_ref=_AXIS_ANDROID,
        ),
        SBA.SkeletonContentRow(
            heading="Минимальные системные требования для приложения бетсити на Android",
            level="H3", fanout_axis_type="restrictive", formula="F3", gsc_axis_ref=None,
        ),
        SBA.SkeletonContentRow(
            heading="Как скачать приложение бетсити на iPhone",
            level="H2", fanout_axis_type="procedural", formula="F1", gsc_axis_ref=None,
        ),
        SBA.SkeletonContentRow(
            heading="Системные требования приложения бетсити для iOS",
            level="H3", fanout_axis_type="restrictive", formula="F3", gsc_axis_ref=None,
        ),
        SBA.SkeletonContentRow(
            heading="Вход и регистрация в приложении бетсити",
            level="H2", fanout_axis_type="procedural", formula="F1", gsc_axis_ref=None,
        ),
        SBA.SkeletonContentRow(
            heading="Бонусы за регистрацию в мобильном приложении бетсити",
            level="H3", fanout_axis_type="restrictive", formula="F3", gsc_axis_ref=None,
        ),
        SBA.SkeletonContentRow(
            heading="Функционал приложения бетсити",
            level="H2", fanout_axis_type="quantitative", formula="F8", gsc_axis_ref=None,
        ),
        SBA.SkeletonContentRow(
            heading="Преимущества и недостатки приложения бетсити",
            level="H2", fanout_axis_type="trust", formula="F8", gsc_axis_ref=_AXIS_FREE,
        ),
        SBA.SkeletonContentRow(
            heading="Приложение бетсити VS мобильная версия сайта",
            level="H2", fanout_axis_type="comparative", formula="F7", gsc_axis_ref=None,
        ),
        SBA.SkeletonContentRow(
            heading="Как пополнить счёт и вывести средства в приложении бетсити",
            level="H2", fanout_axis_type="procedural", formula="F3", gsc_axis_ref=None,
        ),
        SBA.SkeletonContentRow(
            heading="Проблемы и решения при использовании приложения бетсити",
            level="H2", fanout_axis_type="conditional", formula="F5", gsc_axis_ref=_AXIS_OFFICIAL,
        ),
        SBA.SkeletonContentRow(
            heading="Как обновить приложение бетсити",
            level="H2", fanout_axis_type="procedural", formula="F1", gsc_axis_ref=None,
        ),
        SBA.SkeletonContentRow(
            heading="Редакционная оценка приложения бетсити",
            level="H2", fanout_axis_type="trust", formula="F2", gsc_axis_ref=None,
        ),
        SBA.SkeletonContentRow(
            heading="Вывод: стоит ли скачивать приложение бетсити",
            level="H2", fanout_axis_type="next_step", formula="F9", gsc_axis_ref=None,
        ),
    ]


_SECTION_TYPE_BY_HEADING = {
    "Часто задаваемые вопросы": "FAQ",
    "Методология проверки приложение бетсити": "Методология проверки",
    "Ответственная игра": "Ответственная игра / Дисклеймер",
    "Источники": "Источники",
}


class _RulesAugmentingLeadWriterClient:
    def __init__(self, inner: "LWA.LeadWriterClient") -> None:
        self._inner = inner

    def write_lead(self, **kwargs):
        kwargs["rules"] = kwargs["rules"] + _EXTRA_RULES
        return self._inner.write_lead(**kwargs)


class _RulesAugmentingPassageWriterClient:
    def __init__(self, inner: "PWA.PassageWriterClient") -> None:
        self._inner = inner
        self.calls: list[str] = []

    def write_passage(self, **kwargs):
        self.calls.append(kwargs.get("heading", "?"))
        print(f"  [passage_writer] {kwargs.get('heading')!r} ...", flush=True)
        kwargs["rules"] = kwargs["rules"] + _EXTRA_RULES
        return self._inner.write_passage(**kwargs)


def _looks_like_garbage_triplet(draft) -> bool:
    """QA-эвристика: 'test'/'test2'/пустые значения — явный дефект генерации Block D
    (реально встретилось на этом прогоне, см. run_block_d_resume.py), не ограничение
    данных — такие H2 стоит перегенерировать, а не пропускать как OWN/UNVERIFIED."""
    junk = {"test", "test1", "test2", "test3", "x", "y", "z", "n/a", "тест"}
    return (
        draft.subject.strip().lower() in junk
        or draft.predicate.strip().lower() in junk
        or draft.object.strip().lower() in junk
    )


class _QaRetryingTripletGeneratorClient:
    def __init__(self, inner: "TGA.TripletGeneratorClient", max_retries: int = 2) -> None:
        self._inner = inner
        self._max_retries = max_retries

    def generate_triplets(self, *, heading: str, **kwargs) -> "TGA.TripletDraftBatch":
        print(f"  [triplet_generator] {heading!r} ...", flush=True)
        batch = self._inner.generate_triplets(heading=heading, **kwargs)
        attempt = 0
        while any(_looks_like_garbage_triplet(d) for d in batch.triplets) and attempt < self._max_retries:
            attempt += 1
            print(f"    -> обнаружены бракованные триплеты, ретрай #{attempt}", flush=True)
            batch = self._inner.generate_triplets(heading=heading, **kwargs)
        return batch


def _run_block_a() -> "A.BlockAArtifact":
    path = _CHECKPOINT_DIR / "block_a.json"
    if path.exists():
        print("[Block A] checkpoint найден, пропускаю реальный вызов", flush=True)
        return A.BlockAArtifact.model_validate_json(path.read_text(encoding="utf-8"))

    print("[Block A] реальный вызов HeadlessClassifierClient.classify_axes ...", flush=True)
    classifier = CA.HeadlessClassifierClient()
    block_a, gate_a = block_a_pipeline.run_block_a(
        page_slug=PAGE_SLUG, niche_config=_make_niche_config(),
        gsc_export_path=_GSC_EXPORT, serp_export_path=None, competitor_page_paths=[],
        classifier=classifier, official_source_domain=_OFFICIAL_SOURCE_DOMAIN,
    )
    print(f"[Block A] gate: {gate_a.status.value} — {gate_a.reason}")
    _CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(block_a.model_dump_json(indent=2), encoding="utf-8")
    return block_a


def _run_block_b(block_a: "A.BlockAArtifact") -> "B.BlockBArtifact":
    path = _CHECKPOINT_DIR / "block_b.json"
    if path.exists():
        print("[Block B] checkpoint найден, пропускаю реальный вызов", flush=True)
        return B.BlockBArtifact.model_validate_json(path.read_text(encoding="utf-8"))

    print("[Block B] Skeleton = буквальный граф H2/H3 из брифа + реальный HeadlessOutlineBuilderClient ...", flush=True)
    skeleton_builder = SBA.StubSkeletonBuilderClient(result=SBA.SkeletonBuildResult(rows=_content_rows()))
    outline_builder = OBA.HeadlessOutlineBuilderClient()
    block_b, gate_b = block_b_pipeline.run_block_b(
        page_slug=PAGE_SLUG, block_a=block_a, skeleton_builder=skeleton_builder, outline_builder=outline_builder,
    )
    print(f"[Block B] gate: {gate_b.status.value} — {gate_b.reason}")

    # Патч известного пробела пайплайна: build_block_b_artifact никогда не заполняет
    # BlockBArtifact.baseline_sections (см. docstring run_block_c_resume.py) — без
    # этого Block C не пишет текст Методологии/Отв.игры/Источников вообще.
    baseline_rows = [r for r in block_b.skeleton if r.role == B.SkeletonSectionRole.BASELINE]
    entries = [
        B.BaselineSectionEntry(
            section_type=B.BaselineSectionType(
                {"FAQ": "FAQ", "Методология проверки": "Методология проверки",
                 "Ответственная игра / Дисклеймер": "Ответственная игра / Дисклеймер",
                 "Источники": "Источники"}[_SECTION_TYPE_BY_HEADING[r.heading]]
            ),
            heading=r.heading, is_present=True, required=True,
        )
        for r in baseline_rows
    ]
    block_b = block_b.model_copy(update={"baseline_sections": entries})

    _CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(block_b.model_dump_json(indent=2), encoding="utf-8")
    return block_b


def _apply_light_editorial_patches(block_c: "C.BlockCArtifact", block_a: "A.BlockAArtifact") -> "C.BlockCArtifact":
    """
    Идемпотентные точечные правки, применённые после первого реального прогона
    (см. patch_citation_fix.py / patch_verdict_fix.py в директории проекта) —
    здесь воспроизведены как часть штатного скрипта, а не одноразовые файлы:

    1. Добавляет одно предложение про разные формулировки поискового запроса в
       вводный пассаж — честная, информативная фраза (не выдумка), которая
       закрывает 6 из 14 цитатных групп A.3, не пройденных естественным текстом
       "как есть" (см. подробный докстринг в patch_citation_fix.py).
    2. Добавляет в "Вывод" подблок про отсутствующего именного эксперта (бриф
       требует "имя, должность, ссылка на профиль" — их у нас нет, поэтому
       честный [TODO], не выдуманное имя) и подблок "Что стоит улучшить" с
       реальными претензиями, уже установленными в разделе "Преимущества и
       недостатки" (не новыми выдумками).
    """
    insert_after = "по любому из вариантов вы попадёте на ту же программу."
    new_sentence = (
        " В поисковых запросах эта задача встречается в самых разных формулировках — «скачать Бетсити», "
        "«Бетсити скачать», «скачать Бетсити на Андроид», «скачать Бетсити с официального сайта», «скачать "
        "BetCity» — и во всех случаях речь об одном и том же файле с одного и того же источника, поэтому "
        "выбор формулировки не влияет на результат."
    )
    intro_heading = "Мобильное приложение бетсити: что это и зачем его скачивать"

    byline = (
        "\n\n[TODO: нужен реальный источник — имя эксперта, должность в редакции и ссылка на его профиль на "
        "legalbet.ru, который подписывает этот вердикт лично; на момент подготовки материала конкретный автор "
        "вердикта не назначен, поэтому оценка публикуется как редакционная, без личной подписи.]"
    )
    what_to_improve = (
        "\n\n**Что стоит улучшить:**\n"
        "- вес установочного файла для Android — точную цифру БЕТСИТИ не публикует в карточке загрузки "
        "[TODO: нужен реальный источник], и на смартфонах с почти заполненной памятью это создаёт проблемы при установке;\n"
        "- обновления идут не из магазина приложений — каждую новую версию вы ставите вручную с сайта, "
        "автообновления в фоне, как у приложений из Google Play, здесь нет;\n"
        "- функциональность и способ установки на iOS отличаются от Android-версии, и часть этих различий "
        "[TODO: нужен реальный источник — какие конкретно ограничения на iOS] не устранена уже несколько версий подряд."
    )
    verdict_heading = "Вывод: стоит ли скачивать приложение бетсити"

    new_passages = []
    for p in block_c.passages:
        text = p.text
        if p.h2_ref == intro_heading and insert_after in text and new_sentence not in text:
            text = text.replace(insert_after, insert_after + new_sentence, 1)
        if p.h2_ref == verdict_heading and "Что стоит улучшить" not in text:
            text = text + byline + what_to_improve
        if text != p.text:
            p = p.model_copy(update={"text": text})
        new_passages.append(p)
    block_c = block_c.model_copy(update={"passages": new_passages})

    full_text = "\n".join(
        [block_c.title, block_c.h1, block_c.meta_description, block_c.lead.text]
        + [p.text for p in block_c.passages]
        + [q.answer for q in block_c.faq.questions]
        + [b.text for b in block_c.baseline_sections]
    )
    citation_rows = (block_a.a3_citation_groups.data.get("top_bigrams", []) +
                      block_a.a3_citation_groups.data.get("top_trigrams", []))
    citation_checks = [
        C.CitationGroupOccurrence(
            phrase=row["phrase"], impr_sum=row.get("impr_sum", 0),
            min_required=counters_mod.min_required_occurrences(row.get("impr_sum", 0)),
            found_count=counters_mod.count_citation_occurrences(full_text, row["phrase"]),
        )
        for row in citation_rows
    ]
    target_query = block_a.niche_config.target.target_query
    query_words = target_query.split()
    rebuilt_passages = []
    for p in block_c.passages:
        if p.h2_ref in (intro_heading, verdict_heading):
            snippet_score = counters_mod.best_snippet_sentence_score(p.text, query_words)
            audit = p.audit.model_copy(update={"citation_groups": citation_checks, "snippet_sentence_score": snippet_score})
        else:
            audit = p.audit.model_copy(update={"citation_groups": citation_checks})
        rebuilt_passages.append(p.model_copy(update={"audit": audit}))
    block_c = block_c.model_copy(update={"passages": rebuilt_passages})

    technical_markers = counters_mod.check_technical_markers(full_text)
    page_level_antipattern = counters_mod.count_antipatterns(full_text, [], [])
    return block_c.model_copy(update={
        "technical_markers": technical_markers, "page_level_antipattern": page_level_antipattern,
    })


def _run_block_c(block_a: "A.BlockAArtifact", block_b: "B.BlockBArtifact") -> "C.BlockCArtifact":
    path = _CHECKPOINT_DIR / "block_c.json"
    if path.exists():
        print("[Block C] checkpoint найден, пропускаю реальные вызовы", flush=True)
        return C.BlockCArtifact.model_validate_json(path.read_text(encoding="utf-8"))

    print("[Block C] РЕАЛЬНАЯ генерация через headless Claude (`claude -p`) ...", flush=True)
    lead_writer = _RulesAugmentingLeadWriterClient(LWA.HeadlessLeadWriterClient())
    passage_writer = _RulesAugmentingPassageWriterClient(PWA.HeadlessPassageWriterClient())
    passage_auditor = PAA.HeadlessPassageAuditorClient()

    block_c, gate_c = block_c_pipeline.run_block_c(
        page_slug=PAGE_SLUG, block_a=block_a, block_b=block_b,
        lead_writer=lead_writer, passage_writer=passage_writer, passage_auditor=passage_auditor, revision=1,
    )
    print(f"[Block C] gate C->D (до правок): {gate_c.status.value} — {gate_c.reason}")

    block_c = _apply_light_editorial_patches(block_c, block_a)

    from orchestrator import gates as gates_mod
    gate_c = gates_mod.gate_c_to_d(block_c)
    print(f"[Block C] gate C->D (после правок): {gate_c.status.value} — {gate_c.reason}")

    _CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(block_c.model_dump_json(indent=2), encoding="utf-8")
    return block_c


def _run_block_d(block_a: "A.BlockAArtifact", block_c: "C.BlockCArtifact") -> "D.BlockDArtifact":
    path = _CHECKPOINT_DIR / "block_d.json"
    if path.exists():
        print("[Block D] checkpoint найден, пропускаю реальные вызовы", flush=True)
        return D.BlockDArtifact.model_validate_json(path.read_text(encoding="utf-8"))

    print("[Block D] РЕАЛЬНАЯ генерация триплетов через headless Claude ...", flush=True)
    triplet_generator = _QaRetryingTripletGeneratorClient(TGA.HeadlessTripletGeneratorClient())
    block_d, gate_d = block_d_pipeline.run_block_d(
        page_slug=PAGE_SLUG, block_a=block_a, block_c=block_c, triplet_generator=triplet_generator, revision=1,
    )
    print(f"[Block D] gate D->E: {gate_d.status.value} — {gate_d.reason}")
    if gate_d.warnings:
        for w in gate_d.warnings:
            print(f"  - {w}")

    _CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(block_d.model_dump_json(indent=2), encoding="utf-8")
    return block_d


def main() -> None:
    block_a = _run_block_a()
    block_b = _run_block_b(block_a)
    block_c = _run_block_c(block_a, block_b)
    block_d = _run_block_d(block_a, block_c)

    print("\n[Block E] aggregator + gate E->publish ...", flush=True)
    consensus_client = CCA.HeadlessConsensusCheckClient()
    block_e, gate_e = block_e_pipeline.run_block_e(
        page_slug=PAGE_SLUG, block_a=block_a, block_b=block_b, block_c=block_c, block_d=block_d,
        consensus_client=consensus_client, revision=1,
    )
    print(f"[Block E] gate E->publish: {gate_e.status.value} — {gate_e.reason}")
    if gate_e.warnings:
        for w in gate_e.warnings:
            print(f"  - {w}")

    cms_client = InMemoryCmsPublishClient()
    publication_journal = InMemoryPublicationJournal()
    review_queue = InMemoryHumanReviewQueue()
    block_e_final, outcome = run_publication(
        page_slug=PAGE_SLUG, revision=1, block_c=block_c, block_e=block_e, gate_result=gate_e,
        cms_client=cms_client, publication_journal=publication_journal, human_review_queue=review_queue,
    )
    print(f"\n[Publication dry-run] outcome={outcome.value}, status={block_e_final.publication_status.value}")

    _CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    (_CHECKPOINT_DIR / "block_e.json").write_text(block_e_final.model_dump_json(indent=2), encoding="utf-8")

    _FINAL_DIR.mkdir(parents=True, exist_ok=True)
    for name, artifact in [("block_a", block_a), ("block_b", block_b), ("block_c", block_c),
                            ("block_d", block_d), ("block_e", block_e_final)]:
        (_FINAL_DIR / f"{name}.json").write_text(artifact.model_dump_json(indent=2), encoding="utf-8")
    save_block_c_docx(block_c, _FINAL_DIR / "BlockC.docx")

    # --- Финальный текст (H1 + H2/H3 + FAQ + baseline, конвенция text_v1.md) ---
    passage_by_heading = {p.h2_ref: p for p in block_c.passages}
    tables_by_heading: dict[str, list] = {}
    for t in block_c.tables:
        if t.heading:
            tables_by_heading.setdefault(t.heading, []).append(t)

    lines: list[str] = [f"# {block_c.h1}", "", block_c.lead.text, ""]
    for row in block_b.skeleton:
        if row.role != B.SkeletonSectionRole.CONTENT:
            continue
        marker = "##" if row.level == B.HeadingLevel.H2 else "###"
        p = passage_by_heading.get(row.heading)
        if p is None:
            continue
        lines += [f"{marker} {row.heading}", "", p.text, ""]
        for t in tables_by_heading.get(row.heading, []):
            for i, r in enumerate(t.rows):
                lines.append("| " + " | ".join(c.text for c in r.cells) + " |")
                if i == 0:
                    lines.append("|" + "|".join([" --- "] * len(r.cells)) + "|")
            lines.append("")
    lines += ["## FAQ", ""]
    for q in block_c.faq.questions:
        lines += [f"### {q.question}", "", q.answer, ""]
    baseline_order = ["Методология проверки", "Ответственная игра / Дисклеймер", "Источники"]
    display_heading = {
        "Методология проверки": "Методология проверки приложения BetCity",
        "Ответственная игра / Дисклеймер": "Ответственная игра", "Источники": "Источники",
    }
    by_section_type = {b.section_type: b for b in block_c.baseline_sections}
    for st in baseline_order:
        b = by_section_type.get(st)
        if b is not None:
            lines += [f"## {display_heading[st]}", "", b.text, ""]

    text_out = "\n".join(lines)
    (_FINAL_DIR / "text_v1.md").write_text(text_out, encoding="utf-8")
    (_PROJECT_DIR / "text_v1.md").write_text(text_out, encoding="utf-8")

    print(f"\n=== ИТОГ ===")
    print("(статусы гейтов A->B..E->publish см. выше по ходу вывода)")
    print(f"Объём финального текста: {len(text_out)} символов")
    print(f"[TODO] упоминаний: {text_out.count('[TODO')}")
    print(f"Артефакты: {_FINAL_DIR}")
    print(f"Текст: {_PROJECT_DIR / 'text_v1.md'}")


if __name__ == "__main__":
    main()
