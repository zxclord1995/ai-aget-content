"""
run_end_to_end_legalbet_bookmakers_hub.py — сквозной прогон A->B->C->D->E "с нуля"
для страницы /bukmekerskye-kontory/sets/legalnye-v-rossii/ («Легальные букмекерские
конторы России» — hub-страница со списком/рейтингом лицензированных букмекеров РФ,
YMYL, локаль RU). Слаг взят из реального GSC-экспорта самой этой страницы на
legalbet.ru (input/https___legalbet.ru_-Performance-on-Search-2026-09-11.xlsx) —
страница уже существует и переписывается/улучшается, не создаётся с нуля.

Отличия от прогонов bk_* (BetCity/BetBoom/ЛигаСтавок):
  * Это HUB, не product/promo-страница про один бренд: main_entity — категория
    ("легальные букмекерские конторы России"), product_pivot=NONE, нет единого
    official_source_domain -> a5_pfs (OSL-слой) недоступна по конструкции, не по
    нехватке данных.
  * Block B Skeleton строится РЕАЛЬНЫМ HeadlessSkeletonBuilderClient (LLM) из
    осей A.1 + вершин A.7 + GAP-предложений A.11, а не вручную прописанным
    списком строк — впервые в этом наборе прогонов; нет доменной экспертизы,
    чтобы руками разметить структуру рейтинга букмекеров.
  * Живой SERP через xmlriver НЕ используется (сервис на обслуживании на момент
    прогона, code=101) -> serp_export_path=None -> a5/a9/a10/a11/a16 остаются
    available=False. a1 (1001 запрос реального GSC), a3 (цитатные группы из
    GSC), a6/a13 (7 реальных сохранённых страниц конкурентов + законы о
    беттинге) — реальные и не зависят от SERP.
  * Фактовая библиотека (fact_library/) не подключена: она рассчитана на пару
    (vertical, entity) одного бренда, а здесь entity — категория из многих
    букмекеров; подключать её для этой страницы — отдельная задача, не входит
    в этот прогон.

ИДЕМПОТЕНТНОСТЬ: каждый блок пропускает дорогой LLM-пересчёт, если checkpoint
уже есть на диске (projects/legalbet_legalnye_bukmekery_hub/checkpoints/
block_X.json). Чтобы форсировать пересчёт блока — удалите его checkpoint (и все
более поздние) перед запуском.

Запуск: cd "AI agent content" && python3 scripts/run_end_to_end_legalbet_bookmakers_hub.py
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
from agents.block_c import editor_agent as EDA
from agents.block_c import competitor_coverage_agent as CCA
from agents.block_c import pipeline as block_c_pipeline
from agents.block_d import triplet_generator_agent as TGA
from agents.block_d import pipeline as block_d_pipeline
from agents.block_e import consensus_check_agent as CCH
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

PAGE_SLUG = "/bukmekerskye-kontory/sets/legalnye-v-rossii/"
_PROJECT_DIR = _ROOT / "projects" / "legalbet_legalnye_bukmekery_hub"
_CHECKPOINT_DIR = _PROJECT_DIR / "checkpoints"
_FINAL_DIR = _PROJECT_DIR / "final"
_GSC_EXPORT = _PROJECT_DIR / "input" / "gsc_export.xlsx"
_SERP_EXPORT = None  # xmlriver на обслуживании (code=101) на момент прогона
_OFFICIAL_SOURCE_DOMAIN = None  # hub про много брендов, единого официального домена нет

_COMPETITOR_FILES = [
    "Все легальные букмекерские конторы России для ставок на спорт — список с лицензией ФНС на Сентябрь 2026.html",
    "Законы о букмекерах_ как регулируют беттинг, основные положения и нормативно-правовые акты в России.html",
    "Легальные букмекерские конторы в России на 2026 — ТОП официальных букмекеров с лицензией ФНС.html",
    "Легальные букмекеры России - Лучшие букмекерские конторы РФ с официальной лицензией 2026.html",
    "Лучшие букм1екерские конторы 2026 — Рейтинг букмекеров РФ.html",
    "Список букмекеров разрешенных в России – легальные в РФ букмекерские конторы.html",
    "ТОП-16 легальных букмекерских контор в России с лицензией ФНС на 2026 год.html",
]


def _competitor_pages() -> list[Path]:
    root_input = _ROOT / "input"
    return [root_input / name for name in _COMPETITOR_FILES if (root_input / name).exists()]


NOTE_HONESTY = (
    "\n\n## Доп. инструкция для этого прогона (обязательна, приоритет выше стилистических правил выше)\n"
    "Если для конкретного факта (номер/дата лицензии, название СРО, ставка налога, конкретный "
    "букмекер в топе, число букмекеров с лицензией, срок вывода средств, минимальный депозит "
    "конкретной конторы) у тебя нет проверенного источника среди переданных \"Проверенных "
    "фактов\" (key_facts) — НЕ придумывай цифру/имя/дату. Вставь на этом месте маркер "
    "[TODO: нужен реальный источник] прямо в тексте и продолжи мысль вокруг него, не прерывая "
    "абзац и не убирая тему предложения. Общеизвестные, неспециализированные факты (например: "
    "легальные букмекеры в РФ работают через ЦУПИС и платят налог на игорный бизнес; "
    "нелегальные конторы не дают правовой защиты игроку) указывать можно без маркера."
)
NOTE_STRUCTURE = (
    "\n\n## Доп. инструкция для этого прогона (структурная гигиена)\n"
    "1) Возрастное ограничение 18+ и любые формулировки про ответственную игру/"
    "самоограничение — только в разделе «Ответственная игра», в остальных разделах эту "
    "тему не поднимай (max одна короткая отсылка-ссылка, без повтора формулировки).\n"
    "2) Не повторяй полное определение «легальная БК = лицензия ФНС + ЦУПИС + домен .ru» "
    "в каждом разделе — оно уже дано один раз в дефиниционном H2; в остальных разделах "
    "используй эти термины как известные, без повторного разъяснения с нуля.\n"
    "3) Раздел-каталог/таблица с брендами должен реально перечислять бренды построчно, "
    "если для этого переданы факты — не описывай структуру таблицы словами вместо того, "
    "чтобы её построить."
)
_EXTRA_RULES = NOTE_HONESTY + NOTE_STRUCTURE


def _make_niche_config() -> "A.NicheConfig":
    return A.NicheConfig(
        entity_frame=A.EntityFrameConfig(
            main_entity="легальные букмекерские конторы России", entity_type="категория",
            trigger="поиск списка лицензированных букмекеров для легальных ставок в России",
            context="YMYL-ниша беттинга: hub-страница со списком/рейтингом лицензированных "
                    "букмекерских контор РФ, без привязки к одному бренду",
        ),
        niche=A.NicheMeta(
            vertical="беттинг", is_ymyl=True, product_pivot=A.ProductPivot.NONE,
            use_bold_anchor_overlay=False, page_type=A.PageType.HUB,
        ),
        target=A.TargetConfig(target_query="легальные букмекерские конторы в россии", url_slug=PAGE_SLUG),
        inputs_available=A.InputsAvailable(
            gsc_export=True, serp_highlights=False, competitors_list=True, wordstat_export=False
        ),
    )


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


def _infer_baseline_type(heading: str) -> "B.BaselineSectionType | None":
    h = heading.strip().lower()
    if h.startswith("часто задаваемые вопросы"):
        return B.BaselineSectionType.FAQ
    if h.startswith("методология проверки"):
        return B.BaselineSectionType.METHODOLOGY
    if h.startswith("ответственная игра"):
        return B.BaselineSectionType.RESPONSIBLE_GAMING
    if h.startswith("источники"):
        return B.BaselineSectionType.SOURCES
    return None


def _run_block_a() -> "A.BlockAArtifact":
    path = _CHECKPOINT_DIR / "block_a.json"
    if path.exists():
        print("[Block A] checkpoint найден, пропускаю реальный вызов", flush=True)
        return A.BlockAArtifact.model_validate_json(path.read_text(encoding="utf-8"))

    competitor_pages = _competitor_pages()
    print(f"[Block A] OpenRouter-классификатор, без SERP (xmlriver offline) + {len(competitor_pages)} страниц конкурентов:", flush=True)
    for p in competitor_pages:
        print(f"  - {p.name}")

    classifier = CA.OpenRouterClassifierClient()
    block_a, gate_a = block_a_pipeline.run_block_a(
        page_slug=PAGE_SLUG, niche_config=_make_niche_config(),
        gsc_export_path=_GSC_EXPORT, serp_export_path=_SERP_EXPORT,
        competitor_page_paths=competitor_pages,
        classifier=classifier, official_source_domain=_OFFICIAL_SOURCE_DOMAIN,
    )
    print(f"[Block A] gate: {gate_a.status.value} — {gate_a.reason}")
    if gate_a.warnings:
        for w in gate_a.warnings:
            print(f"  - {w}")

    _CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(block_a.model_dump_json(indent=2), encoding="utf-8")
    return block_a


def _run_block_b(block_a: "A.BlockAArtifact") -> "B.BlockBArtifact":
    path = _CHECKPOINT_DIR / "block_b.json"
    if path.exists():
        print("[Block B] checkpoint найден, пропускаю реальный вызов", flush=True)
        return B.BlockBArtifact.model_validate_json(path.read_text(encoding="utf-8"))

    print("[Block B] РЕАЛЬНЫЙ HeadlessSkeletonBuilderClient + HeadlessOutlineBuilderClient ...", flush=True)
    skeleton_builder = SBA.HeadlessSkeletonBuilderClient()
    outline_builder = OBA.HeadlessOutlineBuilderClient()
    block_b, gate_b = block_b_pipeline.run_block_b(
        page_slug=PAGE_SLUG, block_a=block_a, skeleton_builder=skeleton_builder, outline_builder=outline_builder,
    )
    print(f"[Block B] gate: {gate_b.status.value} — {gate_b.reason}")
    if gate_b.warnings:
        for w in gate_b.warnings:
            print(f"  - {w}")

    baseline_rows = [r for r in block_b.skeleton if r.role == B.SkeletonSectionRole.BASELINE]
    entries = []
    for r in baseline_rows:
        st = _infer_baseline_type(r.heading)
        if st is None:
            print(f"  [Block B] не распознан тип baseline-секции: {r.heading!r}, пропущена")
            continue
        entries.append(B.BaselineSectionEntry(section_type=st, heading=r.heading, is_present=True, required=True))
    block_b = block_b.model_copy(update={"baseline_sections": entries})

    _CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(block_b.model_dump_json(indent=2), encoding="utf-8")
    return block_b


def _build_extra_key_facts() -> list[str]:
    """Реальные, проверенные факты для этого прогона — не из fact_library (см. докстринг
    модуля), а руками собранные и перепроверенные минимум по 2 независимым источникам
    (методология, заявленная самой страницей в «Методология проверки»). Источники по
    каждому факту — см. финальный отчёт по этой задаче, здесь только сами утверждения,
    в форме "ярлык: значение" (см. agents/block_c/pipeline.py:309-310).
    """
    return [
        # --- НДФЛ с выигрыша у легального букмекера (ст. 214.7 НК РФ) ---
        # Проверено по 2 независимым сверкам официального текста статьи:
        # consultant.ru (cons_doc_LAW_28165) и base.garant.ru (10900200) — обе цитируют
        # п.1 ст. 214.7: налоговым агентом по ставкам в БК/тотализаторе признаётся сама
        # букмекерская контора, налоговая база = выигрыш минус сумма ставки, БЕЗ порога
        # в рублях. Порог 15 000 ₽ (ниже которого налог платит сам игрок) — это отдельное
        # правило п.2 той же статьи, но ТОЛЬКО для лотерей, не для букмекеров/тотализаторов
        # — частая ошибка в конкурентных статьях, которую эта страница не должна повторять.
        "НДФЛ с выигрыша в легальной букмекерской конторе (ст. 214.7 НК РФ, п.1): "
        "налоговым агентом всегда признаётся сама букмекерская контора, она удерживает "
        "налог при каждой выплате, налоговая база — сумма выигрыша за вычетом суммы ставки; "
        "порога в рублях, ниже которого налог платил бы сам игрок, для ставок в БК нет",
        "Важное уточнение по НДФЛ: порог 15 000 ₽, ниже которого налог декларирует сам "
        "получатель дохода, в ст. 214.7 НК РФ существует, но относится к выигрышам в "
        "лотереях (п.2 статьи), а не к ставкам в букмекерской конторе или тотализаторе (п.1) "
        "— это разные налоговые режимы, их не стоит путать",
        "Стандартная ставка НДФЛ, которую удерживает букмекер как налоговый агент — 13% "
        "(при совокупном годовом доходе физлица свыше 5 млн ₽ часть дохода облагается по "
        "15% по общей прогрессивной шкале НДФЛ, ст. 224 НК РФ)",
        # --- Реестр лицензий ФНС ---
        "Реестр лицензий на организацию и проведение азартных игр в букмекерских конторах "
        "и тотализаторах ведёт ФНС России; точка входа для проверки — раздел «Реестры "
        "лицензий» на официальном сайте nalog.gov.ru "
        "(nalog.gov.ru/rn77/related_activities/registries/licence/), технически данные "
        "сейчас отображаются через государственный портал КНД (knd.gov.ru/registry)",
        # --- СРО букмекеров ---
        # Проверено: legalbet.ru — тот же домен, что и сама эта страница, собственная
        # статья про Ассоциацию букмекерских контор (сентябрь 2026) + прямой заход на
        # сайт bookmakersunion.ru для проверки, что организация реально существует и
        # действует.
        "Действующая саморегулируемая организация букмекеров в России на сентябрь 2026 — "
        "«Первая саморегулируемая организация букмекеров России» (сайт bookmakersunion.ru); "
        "среди её членов — ряд лицензированных операторов ставок",
        "Исторически основной СРО букмекеров была «Ассоциация букмекерских контор», "
        "объединявшая крупных операторов (включая Фонбет, Марафон), но по состоянию на "
        "сентябрь 2026 сайт этой ассоциации не работает, и подать через неё жалобу нельзя",
        "Членство лицензированного букмекера в СРО было обязательным условием получения "
        "лицензии до 1 октября 2021 года; после запуска Единого регулятора азартных игр "
        "(ЕРАИ) и Единого ЦУПИС членство в СРО стало необязательным, часть операторов вышла "
        "из отраслевых объединений",
        "Жалобы на нарушения лицензированного букмекера (необоснованный отказ в выплате, "
        "проблемы с идентификацией, нарушение правил ЦУПИС) принимает Единый регулятор "
        "азартных игр — ЕРАИ (официальный сайт erai.ru)",
        "«Первая саморегулируемая организация букмекеров России» указывает срок "
        "рассмотрения жалобы игрока — не более 10 дней",
        # --- Идентификация в ЦУПИС ---
        # Проверено: 1cupis.ru — сайт самого Единого ЦУПИС (первоисточник) + независимое
        # описание на vprognoze.ru/stavka.tv с конкретными минутами/часами.
        "Идентификация личности в Едином ЦУПИС через Госуслуги (учётная запись с "
        "подтверждённой личностью) обычно занимает несколько минут; при идентификации без "
        "автоматической сверки через Госуслуги или банковское приложение (ручной ввод "
        "данных) проверка может занимать дольше — по независимым описаниям процесса, "
        "вплоть до суток",
        # --- Самоограничение/самоисключение игрока ---
        # Проверено по нескольким независимым новостным источникам сентября 2026
        # (sports.ru, mskagency.ru, tvspb.ru, vedomosti.ru), все ссылаются на один и тот же
        # закон и дают одинаковый срок.
        "С 1 сентября 2026 года в России действует Федеральный закон № 575-ФЗ (подписан "
        "29.12.2025, дополнил статьёй 5 закон № 244-ФЗ от 29.12.2006): физлицо может "
        "установить себе самозапрет на участие в азартных играх (в т.ч. на ставки в "
        "букмекерских конторах) на срок не менее одного года; оформляется лично в МФЦ по "
        "паспорту или через Госуслуги с электронной подписью; досрочно отозвать заявление "
        "нельзя — не ранее чем через 12 месяцев после включения в реестр отказавшихся",
        # --- Каталог брендов (кросс-проверено минимум по 2 независимым сохранённым "
        # "страницам конкурентов из input/, сентябрь 2026) ---
        "По данным нескольких независимых обзорных статей о легальных букмекерах России, "
        "сохранённых в сентябре 2026 года, в список букмекеров с лицензией ФНС и "
        "подключением к Единому ЦУПИС на этот момент входят (список согласован минимум "
        "двумя независимыми источниками, точную актуальную дату проверяйте по реестру "
        "ФНС): PARI, Мелбет, Винлайн (Winline), BetBoom, Бетсити, Фонбет, Леон, Лига "
        "Ставок, Олимпбет, Беттери, Балтбет, Тенниси, Спортбет, Зенит, Бет-М, 24bet — 16 "
        "брендов",
        # --- Дата сверки фактов (собственный факт страницы, не требует внешнего источника) ---
        "Дата последней сверки ключевых фактов на этой странице по первичным источникам — "
        "12 сентября 2026 года",
    ]


def _run_block_c(block_a: "A.BlockAArtifact", block_b: "B.BlockBArtifact") -> "C.BlockCArtifact":
    path = _CHECKPOINT_DIR / "block_c.json"
    if path.exists():
        print("[Block C] checkpoint найден, пропускаю реальные вызовы", flush=True)
        return C.BlockCArtifact.model_validate_json(path.read_text(encoding="utf-8"))

    print("[Block C] РЕАЛЬНАЯ генерация через headless Claude ...", flush=True)
    lead_writer = _RulesAugmentingLeadWriterClient(LWA.HeadlessLeadWriterClient())
    passage_writer = _RulesAugmentingPassageWriterClient(PWA.HeadlessPassageWriterClient())
    passage_auditor = PAA.HeadlessPassageAuditorClient()
    editor = EDA.HeadlessEditorClient()

    block_c, gate_c = block_c_pipeline.run_block_c(
        page_slug=PAGE_SLUG, block_a=block_a, block_b=block_b,
        lead_writer=lead_writer, passage_writer=passage_writer, passage_auditor=passage_auditor,
        revision=1, editor=editor,
        coverage_analyst=CCA.HeadlessCompetitorCoverageClient(),
        extra_key_facts=_build_extra_key_facts(),
    )
    print(f"[Block C] gate C->D: {gate_c.status.value} — {gate_c.reason}")
    if gate_c.warnings:
        for w in gate_c.warnings:
            print(f"  - {w}")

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
    consensus_client = CCH.HeadlessConsensusCheckClient()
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
    baseline_order = [
        B.BaselineSectionType.METHODOLOGY, B.BaselineSectionType.RESPONSIBLE_GAMING, B.BaselineSectionType.SOURCES,
    ]
    by_section_type = {b.section_type: b for b in block_c.baseline_sections}
    for st in baseline_order:
        b = by_section_type.get(st.value)
        if b is not None:
            lines += [f"## {b.section_type}", "", b.text, ""]

    text_out = "\n".join(lines)
    (_FINAL_DIR / "text.md").write_text(text_out, encoding="utf-8")
    (_PROJECT_DIR / "text.md").write_text(text_out, encoding="utf-8")

    print("\n=== ИТОГ ===")
    print("(статусы гейтов A->B..E->publish см. выше по ходу вывода)")
    print(f"Объём финального текста: {len(text_out)} символов")
    print(f"[TODO] упоминаний: {text_out.count('[TODO')}")
    print(f"Артефакты: {_FINAL_DIR}")
    print(f"Текст: {_PROJECT_DIR / 'text.md'}")


if __name__ == "__main__":
    main()
