"""
Пайплайн Блока B: block_a.json -> skeleton_builder_agent (LLM, content-H2) +
baseline_builder (код, 5.1d/5.1f/5.1h) -> skeleton_validator (код, V1-V4) ->
BlockBArtifact -> gate B->C.

Прямое продолжение agents/block_a/pipeline.py: вход этого модуля — именно
BlockAArtifact, который тот пайплайн производит (или любой другой валидный
block_a.json — контракт ТЗ 2.3: "вход агента строго JSON-артефакт предыдущего
блока", не история чата и не сырые файлы напрямую).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import baseline_builder as baseline_builder_mod
import outline_builder_agent as outline_builder_agent_mod
import skeleton_builder_agent as skeleton_builder_agent_mod
import skeleton_validator as skeleton_validator_mod

from agents.block_a import semantic_gap_agent as semantic_gap_agent_mod

from schemas import block_a as A
from schemas import block_b as B
from schemas.common import PipelineBlock

from orchestrator import gates as gates_mod


def _axes_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    if not block_a.a1_gsc_axes.available or not isinstance(block_a.a1_gsc_axes.data, dict):
        return []
    axes = block_a.a1_gsc_axes.data.get("axes")
    return axes if isinstance(axes, list) else []


def _vertex_hints_from_block_a(block_a: "A.BlockAArtifact", limit: int = 15) -> list[str]:
    if not block_a.a7_vertices.available or not isinstance(block_a.a7_vertices.data, dict):
        return []
    vertices = block_a.a7_vertices.data.get("vertices", [])
    return [v["vertex"] for v in vertices[:limit] if "vertex" in v]


def _accepted_gap_h2_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    """Только ACCEPTED H2-предложения (1.5) — PENDING/REJECTED не должны попадать в Skeleton."""
    if not block_a.a11_gap_map.available or not isinstance(block_a.a11_gap_map.data, dict):
        return []
    proposals = block_a.a11_gap_map.data.get("h2_proposals")
    if not isinstance(proposals, list):
        return []
    return [p for p in proposals if isinstance(p, dict) and p.get("status") == "ACCEPTED"]


def _competitor_headings_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    """
    Топ-5 конкурентов буквально (A.6 CSM, схема ограничивает competitors до 5 —
    BlockA6Csm.competitors max_length=5 в schemas/block_a.schema.py), их H2/H3
    заголовки как есть, без прохода через LLM-классификатор (detect_gaps/
    detect_consensus_topics) и без урезания списка.

    До этой правки skeleton_builder_agent.py вообще не получал a6_csm — только
    производные секции (a1 оси, a7 вершины-биграммы из GSC, a11 GAP-предложения).
    a11 — не замена: detect_gaps жёстко ограничен РОВНО 2 H2-предложениями за вызов
    независимо от того, сколько реальных пробелов есть, а detect_consensus_topics
    отдаёт уже переваренную LLM формулировку темы, а не буквальный список
    заголовков конкурентов. В результате модель, набирая H2 до нормы диапазона
    (target_h2_count), не видела реальную структуру топ-5 лидеров SERP вообще и
    добирала недостающее из общих знаний о нише ("Отзывы игроков", "Методология
    рейтинга") — те самые "аишные" заголовки, не подтверждённые ни спросом, ни
    структурой конкурентов ЭТОЙ страницы (реальная жалоба оператора 2026-09-20).

    level 2/3 (H2/H3) только — H1 не сопоставим со Skeleton, H4+ обычно подпункты
    внутри H3, не самостоятельные темы.
    """
    if not block_a.a6_csm.available or not isinstance(block_a.a6_csm.data, dict):
        return []
    competitors = block_a.a6_csm.data.get("competitors")
    if not isinstance(competitors, list):
        return []
    result: list[dict] = []
    for c in competitors:
        if not isinstance(c, dict):
            continue
        headings = [
            {
                "heading_text": h["heading_text"],
                "level": h.get("level"),
                "heading_class": h.get("heading_class"),
                "mapped_axis": h.get("mapped_axis"),
            }
            for h in (c.get("headings") or [])
            if isinstance(h, dict) and h.get("heading_text") and h.get("level") in (2, 3)
        ]
        if headings:
            result.append({
                "competitor_name": c.get("competitor_name", "?"),
                "main_url": c.get("main_url", ""),
                "headings": headings,
            })
    return result


def _competitor_bodies_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    """
    Тот же источник A.6 CSM, что и _competitor_headings_from_block_a, но с
    body_text — нужен только semantic_gap_agent (см. ниже), skeleton_builder
    его не читает и незачем раздувать его вызов лишним полем.
    """
    if not block_a.a6_csm.available or not isinstance(block_a.a6_csm.data, dict):
        return []
    competitors = block_a.a6_csm.data.get("competitors")
    if not isinstance(competitors, list):
        return []
    result: list[dict] = []
    for c in competitors:
        if not isinstance(c, dict):
            continue
        headings = [
            {"heading_text": h["heading_text"], "level": h.get("level"), "heading_class": h.get("heading_class")}
            for h in (c.get("headings") or [])
            if isinstance(h, dict) and h.get("heading_text") and h.get("level") in (1, 2, 3)
        ]
        result.append({
            "competitor_name": c.get("competitor_name", "?"),
            "main_url": c.get("main_url", ""),
            "headings": headings,
            "body_text": c.get("body_text", ""),
        })
    return result


def _niche_context_from_block_a(block_a: "A.BlockAArtifact") -> str:
    ef = block_a.niche_config.entity_frame
    return (
        f"Главная сущность: {ef.main_entity} ({ef.entity_type}). "
        f"Триггер интента: {ef.trigger}. Контекст ниши: {ef.context}."
    )


_GAP_TITLE_OVERLAP_THRESHOLD = 0.35  # доля общих нормализованных слов — выше значит "уже раскрыто у нас"

# 2026-09-26, по прямому запросу оператора: не больше 5 таблиц на всю страницу суммарно
# (обязательные 5.1f + выбор outline_builder), включая обязательные PRODUCT_COMPARISON/
# PROS_CONS — см. вычисление max_additional_tables в build_block_b_artifact.
_MAX_PAGE_TABLES = 5


def _normalized_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[а-яёa-z0-9]+", text.lower()) if len(w) > 2}


def _gap_differentiator_candidates(
    block_a: "A.BlockAArtifact",
    *,
    skeleton_headings: list[str],
    semantic_gap_client: "semantic_gap_agent_mod.SemanticGapClient",
    limit: int = 3,
) -> "tuple[list[str], list]":
    """Возвращает (differentiator_candidates, subintent_inventory) — второе
    добавлено 2026-09-24 (Ф3 SIC, 2.2 плана внедрения legalbet-skill): тот же
    вызов semantic_gap_client.analyze() уже даёт subintent_inventory, раньше
    отбрасывался вместе с остальным result после выборки differentiator'ов."""
    """
    Правило 2.5-differentiator (2026-09-22, по прямому запросу оператора,
    сессия разбора legalbet_vse_promokodi): semantic_gap_agent видит реально
    построенный Skeleton (не только конкурентов), поэтому вызывается ЗДЕСЬ —
    между skeleton_builder и outline_builder, — а не в Block A, где своего
    skeleton ещё нет и не с чем сверить is_gap-находки, кроме конкурентов.
    Промпт-агент (rules/semantic_gap_rules.md) оставлен как есть — оператор
    попросил сначала протестировать саму проводку, не трогая формулировки.

    Топ-3 (без ручного апрува, в отличие от старого GAP в Block A — прямой
    выбор оператора: "автоматически топ-3") is_gap-пунктов, которых ЕЩЁ НЕТ
    ни у конкурентов (это уже даёт сам агент через is_gap), ни в НАШЕМ
    собственном Skeleton (это добавляем здесь: простое пересечение по
    нормализованным словам заголовка — не нужен LLM для этого сравнения,
    полноценная семантика уже была потрачена внутри самого semantic_gap_agent).
    Возвращаются как FAQ-кандидаты с явной меткой объёма (300-500 символов —
    прямой запрос оператора: короткие дифференциаторы, не полноценные H2,
    потому что за этими осями нет подтверждённого поискового спроса).
    """
    if not block_a.a6_csm.available:
        return [], []
    competitors = _competitor_bodies_from_block_a(block_a)
    if not any(c["body_text"] for c in competitors):
        return [], []

    result = semantic_gap_client.analyze(
        target_query=block_a.niche_config.target.target_query,
        page_slug=block_a.meta.page_slug,
        niche_context=_niche_context_from_block_a(block_a),
        gsc_axes=_axes_from_block_a(block_a),
        paa_questions=_faq_candidate_questions_from_block_a(block_a, limit=20),
        competitors=competitors,
        rules=semantic_gap_agent_mod.load_rules_slice(),
    )

    our_heading_words = [_normalized_words(h) for h in skeleton_headings]

    def _already_covered(title: str) -> bool:
        title_words = _normalized_words(title)
        if not title_words:
            return False
        for h_words in our_heading_words:
            if not h_words:
                continue
            overlap = len(title_words & h_words) / min(len(title_words), len(h_words))
            if overlap >= _GAP_TITLE_OVERLAP_THRESHOLD:
                return True
        return False

    picked: list[str] = []
    for item in result.structure:
        if len(picked) >= limit:
            break
        if not item.is_gap or not item.gap_reasoning:
            continue
        if _already_covered(item.title):
            continue
        picked.append(
            f"[ДИФФЕРЕНЦИАТОР — нет ни у конкурентов, ни в нашем плане, ответ "
            f"300-500 символов, не разворачивать в общую механику]: {item.title} "
            f"— {item.gap_reasoning}"
        )
    return picked, result.subintent_inventory


def _compute_subintent_coverage(
    subintents: list, skeleton_headings: list[str], faq_questions: list[str],
) -> "B.SubintentCoverage":
    """
    Ф3 SIC (SPEC-перестройка legalbet-text) — код, не LLM: подинтент считается
    закрытым, если его phrasing пересекается (тот же порог _GAP_TITLE_OVERLAP_
    THRESHOLD, что уже использует _gap_differentiator_candidates выше) с любым
    заголовком Skeleton'а ИЛИ любым FAQ-вопросом. Одна и та же проверка
    "уместилось ли это на странице", применённая к другому списку целей.
    """
    haystacks = [_normalized_words(h) for h in skeleton_headings] + [_normalized_words(q) for q in faq_questions]

    def _closed(phrasing: str) -> bool:
        words = _normalized_words(phrasing)
        if not words:
            return False
        for h_words in haystacks:
            if not h_words:
                continue
            overlap = len(words & h_words) / min(len(words), len(h_words))
            if overlap >= _GAP_TITLE_OVERLAP_THRESHOLD:
                return True
        return False

    core_total = core_closed = peripheral_total = peripheral_closed = 0
    uncovered_core: list[str] = []
    for s in subintents:
        closed = _closed(s.phrasing)
        if s.is_core:
            core_total += 1
            if closed:
                core_closed += 1
            else:
                uncovered_core.append(s.phrasing)
        else:
            peripheral_total += 1
            if closed:
                peripheral_closed += 1

    return B.SubintentCoverage(
        core_total=core_total, core_closed=core_closed,
        peripheral_total=peripheral_total, peripheral_closed=peripheral_closed,
        uncovered_core_phrasings=uncovered_core,
    )


def _intent_candidates_from_block_a(block_a: "A.BlockAArtifact") -> list[dict]:
    """Page Intent Set (A.17, intent_library/) — только decision != SKIP, каждое с
    default_formula из каталога. Пусто, если a17 недоступна (страница собрана без
    intent_library_vertical) — тот же паттерн 'нет источника', что у accepted_gap_h2."""
    if not block_a.a17_intent_coverage.available or not isinstance(block_a.a17_intent_coverage.data, dict):
        return []
    matrix = block_a.a17_intent_coverage.data.get("matrix", []) or []
    return [
        {
            "intent_id": e["intent_id"], "decision": e["decision"],
            "default_formula": e["default_formula"], "description": e["description"],
        }
        for e in matrix
        if isinstance(e, dict) and e.get("decision") not in (None, "SKIP")
    ]


def _format_key_fact(row: dict) -> str:
    """PfsRow.scope=niche_generic (2026-09-28) — общая норма ниши, не проверена для
    конкретной сущности страницы (см. схема PfsRowScope) — размечаем текстом прямо
    в строке key_facts, а не тихо: outline_builder не смотрит на поле scope, но
    видит эту фразу и не должен приписывать факт брендy как подтверждённый."""
    line = f"{row['parameter']}: {row['value']}"
    if row.get("scope") == "niche_generic":
        return f"[общее по нише, не подтверждено для бренда] {line}"
    return line


def _key_facts_from_block_a(block_a: "A.BlockAArtifact", limit: int = 60) -> list[str]:
    """limit был 20 — та же правка и то же обоснование, что у одноимённой функции
    в agents/block_c/pipeline.py (см. её докстринг): на hub-страницах топ-20
    a5_pfs почти целиком общие юридические факты, per-brand специфика (нужна
    outline_builder для разумного must_use_facts на H2) обрезалась целиком."""
    if not block_a.a5_pfs.available or not isinstance(block_a.a5_pfs.data, dict):
        return []
    rows = block_a.a5_pfs.data.get("rows", []) or []
    valid_rows = [r for r in rows if isinstance(r, dict) and "parameter" in r and "value" in r]
    ranked = _rank_facts_by_product_relevance(valid_rows, block_a.niche_config)
    return [_format_key_fact(r) for r in ranked[:limit]]


# 2026-09-26 — см. докстринг-объяснение в agents/block_c/pipeline.py (та же функция,
# та же находка: a5_pfs на 80%+ общие по-брендовые факты, не про продукт страницы;
# rows[:limit] брал их позиционно, outline_builder получал пул, где нерелевантных
# фактов физически больше — реальный кейс: "Сравнение фрибетов по условиям" получила
# в must_use_facts год основания и размер Android-приложения ВСЕХ 14 брендов).
_PIVOT_RELEVANCE_KEYWORDS: dict["A.ProductPivot", tuple[str, ...]] = {
    A.ProductPivot.PROMOKOD: ("промокод",),
    A.ProductPivot.BONUS: ("бонус", "акци"),
    A.ProductPivot.FREEBET: ("фрибет", "бесплатн"),
    A.ProductPivot.TARIFF: ("тариф",),
    A.ProductPivot.POLIS: ("полис", "страхов"),
}


def _product_relevance_keywords(niche_config: "A.NicheConfig") -> tuple[str, ...]:
    keywords = list(_PIVOT_RELEVANCE_KEYWORDS.get(niche_config.niche.product_pivot, ()))
    for word in re.findall(r"[а-яё]{5,}", niche_config.entity_frame.main_entity.lower()):
        keywords.append(word[:6])
    return tuple(dict.fromkeys(keywords))


def _rank_facts_by_product_relevance(rows: list[dict], niche_config: "A.NicheConfig") -> list[dict]:
    keywords = _product_relevance_keywords(niche_config)
    if not keywords:
        return rows

    def _is_relevant(r: dict) -> bool:
        text = f"{r['parameter']} {r['value']}".lower()
        return any(kw in text for kw in keywords)

    return sorted(rows, key=lambda r: not _is_relevant(r))


def _faq_candidate_questions_from_block_a(block_a: "A.BlockAArtifact", limit: int = 20) -> list[str]:
    """
    Тот же источник и та же логика буквального дедупа, что раньше жила в
    agents/block_c/pipeline.py (правило 1.4j) — но здесь лимит выше (20, не 8):
    это СЫРЫЕ кандидаты для outline_builder_agent.py, который сам схлопывает
    near-duplicate вопросы по смыслу (буквальный дедуп ниже ловит только
    ТОЧНЫЕ повторы после нормализации, не семантические — 'как ввести промокод
    бет бум' и 'как ввести промокод при регистрации бет бум' для него разные).
    """
    seen_norm: set[str] = set()
    result: list[str] = []

    if block_a.a4_paa_map.available and isinstance(block_a.a4_paa_map.data, dict):
        for q in block_a.a4_paa_map.data.get("questions", []) or []:
            if isinstance(q, dict) and q.get("question"):
                text = q["question"]
                key = text.strip().rstrip("?").lower()
                if key not in seen_norm:
                    seen_norm.add(key)
                    result.append(text)

    if len(result) < limit and block_a.a13_question_map.available and isinstance(block_a.a13_question_map.data, dict):
        raw_questions = block_a.a13_question_map.data.get("questions", []) or []
        raw_questions = sorted(raw_questions, key=lambda q: q.get("impr_gsc", 0) if isinstance(q, dict) else 0, reverse=True)
        for q in raw_questions:
            if len(result) >= limit:
                break
            if not isinstance(q, dict) or not q.get("question_normalized"):
                continue
            text = q["question_normalized"]
            key = text.strip().rstrip("?").lower()
            if key not in seen_norm:
                seen_norm.add(key)
                result.append(text)

    return result[:limit]


# Канонический порядок чтения content-H2 (2026-09-17, по прямому отзыву
# оператора на реальном черновике — "структура текста кал"): до этой правки
# итоговый порядок H2 был буквально порядком строк в ответе skeleton_builder —
# ничем не перепроверялся и не переупорядочивался (ни один существующий код не
# трогает порядок вообще). LLM на реальных прогонах регулярно выдаёт рваную
# последовательность (определение сущности — в конце, после инструкции
# регистрации и бонусов; тематически близкие разделы раскиданы по разным
# концам страницы) — то же самое отдельно и независимо ловил editor_agent.py
# почти в каждом прогоне (structural_issues), просто раньше это ни на что не
# влияло (см. EditorReviewSummary/gate_c_to_d). Порядок восстанавливаемый и
# сравниваемый факт (fanout_axis_type уже посчитан для V4), поэтому это код, а
# не ещё один вопрос к модели (ТЗ 2.5) — сортировка по стабильному ключу, не
# переспрашивание. Ось "зачем" -> "можно ли доверять" -> "что выбрать/сравнить"
# -> "когда не подходит" -> "как сделать" -> "что дальше" — стандартный порядок
# для информационной YMYL-страницы, разведанный практикой этого пайплайна, не
# абстрактная теория. Ряды без fanout_axis_type (GAP-предложения, вершины-
# подсказки, NICHE_DIFFERENTIATOR без явного типа) — между "когда не подходит"
# и "как сделать": обычно это дополнительный контекст, не инструкция и не
# ядро-определение. sorted() стабильна — внутри одного приоритета относительный
# порядок модели сохраняется (какая-то локальная логика в нём обычно есть).
_READING_ORDER_PRIORITY: dict["B.FanOutAxisType | None", int] = {
    B.FanOutAxisType.DEFINITIONAL: 0,
    B.FanOutAxisType.TRUST: 1,
    B.FanOutAxisType.QUANTITATIVE: 2,
    B.FanOutAxisType.COMPARATIVE: 2,
    B.FanOutAxisType.RESTRICTIVE: 3,
    B.FanOutAxisType.CONDITIONAL: 3,
    None: 4,
    B.FanOutAxisType.PROCEDURAL: 5,
    B.FanOutAxisType.NEXT_STEP: 6,
}


def _reading_order_key(row: "B.SkeletonRow") -> int:
    return _READING_ORDER_PRIORITY.get(row.fanout_axis_type, 4)


def _to_skeleton_row(
    content_row: "skeleton_builder_agent_mod.SkeletonContentRow",
    number: int,
    axes_by_name: dict[str, dict],
    brief_by_heading: dict[str, "outline_builder_agent_mod.OutlineRowBrief"],
    valid_intent_ids: frozenset[str] = frozenset(),
) -> "B.SkeletonRow":
    axis = axes_by_name.get(content_row.gsc_axis_ref) if content_row.gsc_axis_ref else None
    # Модель иногда пишет gsc_axis_ref, не совпадающий ни с одним реальным axis_name
    # из A.1 (H2 придуман из общих знаний ниши или неточно назвал ось) — раньше это
    # значение всё равно попадало в SkeletonRow.gsc_axis_ref как есть: строка выглядела
    # "привязанной к оси", хотя axes_by_name.get() уже вернул None и axis_class/impr_pct
    # остались пустыми. Обнаружено по реальному прогону (оператор попросил разобраться,
    # откуда берутся нерелевантные H2 без реальной привязки к спросу) — обнуляем здесь,
    # чтобы поле само по себе было честным сигналом "эта строка реально закрывает ось",
    # а не тем, что модель написала.
    #
    # valid_intent_ids (2026-09-17, сразу после подключения intent_library к
    # реальному прогону): H2-строки из Page Intent Set пишут в это же поле
    # gsc_axis_ref буквально intent_id ("rating_methodology"), не имя GSC-оси —
    # так и задумано в промпте skeleton_builder_agent.py ("укажи буквально сам
    # intent_id... так видно происхождение H2 в дальнейшем аудите"). Без этого
    # списка проверка выше не отличила бы законный intent_id от придуманной
    # оси и тут же обнулила бы его — то есть подключение intent_library молча
    # ломалось бы этой более ранней (тоже верной для своего случая) правкой.
    is_intent_ref = content_row.gsc_axis_ref in valid_intent_ids
    validated_axis_ref = content_row.gsc_axis_ref if (axis is not None or is_intent_ref) else None
    axis_class = None
    impr_pct = None
    if axis is not None:
        class_name = axis.get("class_1_4h")
        if class_name:
            axis_class = B.AxisClass1_4h(class_name)
        impr_pct = axis.get("impr_pct")

    try:
        formula = B.PassageFormula(content_row.formula)
    except ValueError:
        formula = None
    try:
        fanout_type = B.FanOutAxisType(content_row.fanout_axis_type)
    except ValueError:
        fanout_type = None
    try:
        level = B.HeadingLevel(content_row.level)
    except ValueError:
        level = B.HeadingLevel.H2

    brief = brief_by_heading.get(content_row.heading)

    return B.SkeletonRow(
        number=number,
        heading=content_row.heading,
        level=level,
        gsc_axis_ref=validated_axis_ref,
        formula=formula,
        impr_pct=impr_pct,
        role=B.SkeletonSectionRole.CONTENT,
        axis_class=axis_class,
        fanout_axis_type=fanout_type,
        content_brief=brief.content_brief if brief else None,
        key_theses=brief.key_theses if brief else [],
        constraints=brief.constraints if brief else [],
        must_use_facts=brief.must_use_facts if brief else [],
    )


def build_block_b_artifact(
    *,
    page_slug: str,
    block_a: "A.BlockAArtifact",
    skeleton_builder: "skeleton_builder_agent_mod.SkeletonBuilderClient",
    outline_builder: "outline_builder_agent_mod.OutlineBuilderClient",
    semantic_gap_client: "semantic_gap_agent_mod.SemanticGapClient | None" = None,
    revision: int = 1,
) -> "B.BlockBArtifact":
    rules = skeleton_builder_agent_mod.load_rules_slice()
    axes = _axes_from_block_a(block_a)
    axes_by_name = {a["axis_name"]: a for a in axes if "axis_name" in a}

    # target_h2_count — тот же справочник норм, что гейт B->C проверяет постфактум
    # (orchestrator/gates.py:H2_COUNT_NORMS_BY_PAGE_TYPE) — теперь ещё и заранее в промпте,
    # а не только как post-hoc warning после уже построенного слишком короткого skeleton.
    page_type_value = block_a.niche_config.niche.page_type.value
    target_h2_count = gates_mod.H2_COUNT_NORMS_BY_PAGE_TYPE.get(page_type_value)

    # reserved_headings — 5.1f/5.1h секции code добавит, ТОЛЬКО если product_pivot != NONE
    # (см. baseline_builder.build_product_ymyl_rows/build_decision_support_rows) — раньше
    # промпт запрещал их модели безусловно, из-за чего на страницах с product_pivot=NONE
    # одобренный accepted_gap_h2 с похожим заголовком ("Преимущества и недостатки...")
    # отбрасывался моделью как мнимый дубль зарезервированного, хотя код его не добавляет.
    reserved_headings = (
        list(skeleton_builder_agent_mod.PRODUCT_PIVOT_RESERVED_HEADINGS)
        if block_a.niche_config.niche.product_pivot != A.ProductPivot.NONE
        else []
    )

    intent_candidates = _intent_candidates_from_block_a(block_a)
    valid_intent_ids = frozenset(c["intent_id"] for c in intent_candidates if "intent_id" in c)

    build_result = skeleton_builder.build_content_skeleton(
        axes=axes,
        vertex_hints=_vertex_hints_from_block_a(block_a),
        accepted_gap_h2=_accepted_gap_h2_from_block_a(block_a),
        target_query=block_a.niche_config.target.target_query,
        rules=rules,
        target_h2_count=target_h2_count,
        reserved_headings=reserved_headings,
        intent_candidates=intent_candidates,
        competitor_headings=_competitor_headings_from_block_a(block_a),
    )

    # --- Outline: второй вызов, ПОСЛЕ структуры — видит весь Skeleton + весь
    # пул фактов + все FAQ-кандидаты разом, поэтому может развести их так, чтобы
    # H2/FAQ не отвечали одно и то же (см. docstring outline_builder_agent.py) ---
    key_facts = _key_facts_from_block_a(block_a)
    faq_candidates = _faq_candidate_questions_from_block_a(block_a)

    # --- GAP-дифференциаторы (правило 2.5-differentiator, 2026-09-22) — semantic_gap_agent
    # вызывается ЗДЕСЬ, а не в Block A, потому что ему есть с чем сверять "уже раскрыто у
    # нас": реально построенный build_result.rows, не только конкуренты. Опционально (None
    # по умолчанию) — пайплайн работает и без него, просто без этого источника FAQ. ---
    subintent_inventory: list = []
    if semantic_gap_client is not None:
        differentiator_candidates, subintent_inventory = _gap_differentiator_candidates(
            block_a,
            skeleton_headings=[r.heading for r in build_result.rows],
            semantic_gap_client=semantic_gap_client,
        )
        faq_candidates = faq_candidates + differentiator_candidates

    # Бюджет таблиц на странице (2026-09-26, по прямому запросу оператора: "минимум 2,
    # максимум 5 таблиц, модель распределяет по заголовкам") — считается ЗДЕСЬ, до вызова
    # outline_builder, тем же условием, что baseline_builder.build_product_ymyl_rows ниже
    # использует для PRODUCT_COMPARISON/PROS_CONS (обе роли форсируют формат comparison_table,
    # см. agents/block_c/pipeline.py::_STRUCTURAL_ROLE_FORMAT) — эти 2 секции появятся в
    # Skeleton независимо от LLM, не по выбору outline_builder, поэтому вычитаются из общего
    # лимита заранее, а не дублируются его собственным решением.
    _forced_table_sections = (
        2 if (block_a.niche_config.niche.is_ymyl and block_a.niche_config.niche.product_pivot != A.ProductPivot.NONE)
        else 0
    )
    max_additional_tables = max(0, _MAX_PAGE_TABLES - _forced_table_sections)

    outline_result = outline_builder.build_outline(
        skeleton_headings=[
            {"heading": r.heading, "gsc_axis_ref": r.gsc_axis_ref, "formula": r.formula}
            for r in build_result.rows
        ],
        key_facts=key_facts,
        faq_candidate_questions=faq_candidates,
        rules=rules,
        max_additional_tables=max_additional_tables,
    )
    brief_by_heading = {b.heading: b for b in outline_result.row_briefs}
    # Защита от того, что модель вернула heading, которого нет в Skeleton, или превысила
    # свой же лимит (structured output не гарантирует соблюдение текстовой инструкции) —
    # тот же принцип, что gate_b_to_c дальше делает с остальными полями outline_result.
    _valid_content_headings = {r.heading for r in build_result.rows}
    table_headings = [h for h in outline_result.table_headings if h in _valid_content_headings][:max_additional_tables]

    content_rows = [
        _to_skeleton_row(
            row, number=i + 1, axes_by_name=axes_by_name, brief_by_heading=brief_by_heading,
            valid_intent_ids=valid_intent_ids,
        )
        for i, row in enumerate(build_result.rows)
    ]
    # Переупорядочивание + перенумерация по читательскому потоку — см. докстринг
    # _READING_ORDER_PRIORITY. number должен отражать ФИНАЛЬНЫЙ порядок страницы:
    # Block C использует его косвенно через порядок content_rows при сборке
    # "уже прочитанного" контекста (prior_headings) — если не перенумеровать
    # здесь, тот контекст тоже будет в исходном рваном порядке модели.
    content_rows = sorted(content_rows, key=_reading_order_key)
    content_rows = [row.model_copy(update={"number": i + 1}) for i, row in enumerate(content_rows)]

    full_skeleton = baseline_builder_mod.assemble_full_skeleton(content_rows, block_a.niche_config)
    validation = skeleton_validator_mod.build_validation(axes, full_skeleton)
    baseline_sections = baseline_builder_mod.infer_baseline_section_entries(full_skeleton)

    faq_outline_rows = [
        B.FaqOutlineRow(question=e.question, content_brief=e.content_brief, must_use_facts=e.must_use_facts)
        for e in outline_result.faq_outline
    ]

    subintent_coverage = (
        _compute_subintent_coverage(
            subintent_inventory,
            skeleton_headings=[r.heading for r in full_skeleton],
            faq_questions=[r.question for r in faq_outline_rows],
        )
        if subintent_inventory else None
    )

    return B.BlockBArtifact(
        faq_outline=faq_outline_rows,
        meta=B.ArtifactMeta(
            page_slug=page_slug, block=PipelineBlock.B, revision=revision,
            page_type=block_a.niche_config.niche.page_type,
        ),
        skeleton=full_skeleton,
        baseline_sections=baseline_sections,
        validation=validation,
        subintent_coverage=subintent_coverage,
        table_headings=table_headings,
    )


def run_block_b(**kwargs) -> tuple["B.BlockBArtifact", "gates_mod.GateResult"]:
    """Удобная обёртка: собрать артефакт и сразу прогнать через гейт B->C."""
    artifact = build_block_b_artifact(**kwargs)
    gate_result = gates_mod.gate_b_to_c(artifact)
    return artifact, gate_result
