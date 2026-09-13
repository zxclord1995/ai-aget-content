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

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import baseline_builder as baseline_builder_mod
import outline_builder_agent as outline_builder_agent_mod
import skeleton_builder_agent as skeleton_builder_agent_mod
import skeleton_validator as skeleton_validator_mod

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


def _key_facts_from_block_a(block_a: "A.BlockAArtifact", limit: int = 20) -> list[str]:
    if not block_a.a5_pfs.available or not isinstance(block_a.a5_pfs.data, dict):
        return []
    rows = block_a.a5_pfs.data.get("rows", []) or []
    return [
        f"{r['parameter']}: {r['value']}"
        for r in rows[:limit]
        if isinstance(r, dict) and "parameter" in r and "value" in r
    ]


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


def _to_skeleton_row(
    content_row: "skeleton_builder_agent_mod.SkeletonContentRow",
    number: int,
    axes_by_name: dict[str, dict],
    brief_by_heading: dict[str, "outline_builder_agent_mod.OutlineRowBrief"],
) -> "B.SkeletonRow":
    axis = axes_by_name.get(content_row.gsc_axis_ref) if content_row.gsc_axis_ref else None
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
        gsc_axis_ref=content_row.gsc_axis_ref,
        formula=formula,
        impr_pct=impr_pct,
        role=B.SkeletonSectionRole.CONTENT,
        axis_class=axis_class,
        fanout_axis_type=fanout_type,
        content_brief=brief.content_brief if brief else None,
        must_use_facts=brief.must_use_facts if brief else [],
    )


def build_block_b_artifact(
    *,
    page_slug: str,
    block_a: "A.BlockAArtifact",
    skeleton_builder: "skeleton_builder_agent_mod.SkeletonBuilderClient",
    outline_builder: "outline_builder_agent_mod.OutlineBuilderClient",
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

    build_result = skeleton_builder.build_content_skeleton(
        axes=axes,
        vertex_hints=_vertex_hints_from_block_a(block_a),
        accepted_gap_h2=_accepted_gap_h2_from_block_a(block_a),
        target_query=block_a.niche_config.target.target_query,
        rules=rules,
        target_h2_count=target_h2_count,
        reserved_headings=reserved_headings,
        intent_candidates=_intent_candidates_from_block_a(block_a),
    )

    # --- Outline: второй вызов, ПОСЛЕ структуры — видит весь Skeleton + весь
    # пул фактов + все FAQ-кандидаты разом, поэтому может развести их так, чтобы
    # H2/FAQ не отвечали одно и то же (см. docstring outline_builder_agent.py) ---
    key_facts = _key_facts_from_block_a(block_a)
    faq_candidates = _faq_candidate_questions_from_block_a(block_a)
    outline_result = outline_builder.build_outline(
        skeleton_headings=[
            {"heading": r.heading, "gsc_axis_ref": r.gsc_axis_ref, "formula": r.formula}
            for r in build_result.rows
        ],
        key_facts=key_facts,
        faq_candidate_questions=faq_candidates,
        rules=rules,
    )
    brief_by_heading = {b.heading: b for b in outline_result.row_briefs}

    content_rows = [
        _to_skeleton_row(row, number=i + 1, axes_by_name=axes_by_name, brief_by_heading=brief_by_heading)
        for i, row in enumerate(build_result.rows)
    ]

    full_skeleton = baseline_builder_mod.assemble_full_skeleton(content_rows, block_a.niche_config)
    validation = skeleton_validator_mod.build_validation(axes, full_skeleton)

    faq_outline_rows = [
        B.FaqOutlineRow(question=e.question, content_brief=e.content_brief, must_use_facts=e.must_use_facts)
        for e in outline_result.faq_outline
    ]

    return B.BlockBArtifact(
        faq_outline=faq_outline_rows,
        meta=B.ArtifactMeta(
            page_slug=page_slug, block=PipelineBlock.B, revision=revision,
            page_type=block_a.niche_config.niche.page_type,
        ),
        skeleton=full_skeleton,
        validation=validation,
    )


def run_block_b(**kwargs) -> tuple["B.BlockBArtifact", "gates_mod.GateResult"]:
    """Удобная обёртка: собрать артефакт и сразу прогнать через гейт B->C."""
    artifact = build_block_b_artifact(**kwargs)
    gate_result = gates_mod.gate_b_to_c(artifact)
    return artifact, gate_result
