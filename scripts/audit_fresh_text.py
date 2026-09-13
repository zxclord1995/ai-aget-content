"""
Прогоняет текст, написанный субагентом по аутлайну (scripts/_betboom_fresh_checkpoints/
text_v_fresh.md), через РЕАЛЬНЫЕ проверочные механизмы Block C (7-критериальный
аудит на пассаж + гейт C->D: Snippet Sentence Score >= 0.9) и Block D (Hallucination
Audit + Mention Channels + гейт D->E).

Не генерирует текст заново — берёт уже написанный субагентом текст и оборачивает его
в BlockCArtifact, подставляя вычисленные (counters.py) и семантические (passage_auditor,
LLM) поля аудита, ровно как это сделал бы agents/block_c/pipeline.py, если бы
passage_writer вернул именно этот текст.

Один явный пробел: в тексте субагента нет отдельного "lead"-абзаца (аутлайн его не
запрашивал — это сам по себе пробел шаблона аутлайна, см. итог прогона). Чтобы не
подделывать этот кусок эвристикой, здесь используется РЕАЛЬНЫЙ lead_writer (тот же
компонент, что в штатном Block C) — честный, а не выдуманный лид/title/meta.

Раздел про product_comparison/pros_cons/support_contacts/decision_when_not/
decision_scenarios (5.1f/5.1h) сюда не включается: аутлайн их намеренно не
запрашивал (решение пользователя из прошлой сессии — "Дополнительные обязательные
разделы убираем"), поэтому текста для них просто нет. Схема BlockCArtifact это
допускает (tables/baseline_sections не имеют min_length).

Запуск: cd "AI agent content" && python3 scripts/audit_fresh_text.py
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents import headless_claude as headless_claude_mod
from agents.block_c import counters as counters_mod
from agents.block_c import lead_writer_agent as LWA
from agents.block_c import passage_auditor_agent as PAA
from agents.block_c import pipeline as block_c_pipeline_mod
from agents.block_d import pipeline as block_d_pipeline
from agents.block_d import triplet_generator_agent as TGA

from schemas import block_a as A
from schemas import block_b as B
from schemas import block_c as C
from schemas import block_d as D
from schemas.common import PipelineBlock

from orchestrator import gates as gates_mod

_CHECKPOINT_DIR = _ROOT / "scripts" / "_betboom_fresh_checkpoints"
PAGE_SLUG = "/bk/betboom/promokod/"


def _retry(fn, *, attempts: int = 2, label: str = ""):
    last_exc = None
    for i in range(attempts):
        try:
            return fn()
        except headless_claude_mod.HeadlessClaudeError as exc:
            last_exc = exc
            print(f"  [{label}] попытка {i + 1}/{attempts} упала: {exc}", flush=True)
            time.sleep(3)
    raise last_exc


# ---------------------------------------------------------------------------
# Парсинг markdown-текста субагента в секции
# ---------------------------------------------------------------------------

_H1_RE = re.compile(r"^#\s+(.+)$", re.MULTILINE)
_H2_RE = re.compile(r"^##\s+(.+)$", re.MULTILINE)
_H3_RE = re.compile(r"^###\s+(.+)$", re.MULTILINE)


def parse_subagent_text(raw: str) -> tuple[str, dict[str, str], dict[str, str]]:
    """Возвращает (h1, {h2_heading: body}, {faq_question: answer})."""
    h1_match = _H1_RE.search(raw)
    h1 = h1_match.group(1).strip() if h1_match else ""

    h2_positions = [(m.start(), m.group(1).strip()) for m in _H2_RE.finditer(raw)]
    h2_bodies: dict[str, str] = {}
    faq: dict[str, str] = {}

    for i, (pos, heading) in enumerate(h2_positions):
        end = h2_positions[i + 1][0] if i + 1 < len(h2_positions) else len(raw)
        block = raw[pos:end]
        block = _H2_RE.sub("", block, count=1).strip()

        if heading.strip().upper() == "FAQ" or "faq" in heading.lower():
            h3_positions = [(m.start(), m.group(1).strip()) for m in _H3_RE.finditer(block)]
            for j, (qpos, question) in enumerate(h3_positions):
                qend = h3_positions[j + 1][0] if j + 1 < len(h3_positions) else len(block)
                qblock = block[qpos:qend]
                qblock = _H3_RE.sub("", qblock, count=1).strip()
                faq[question] = qblock
        else:
            h2_bodies[heading] = block

    return h1, h2_bodies, faq


def _match_heading(target: str, available: dict[str, str]) -> str | None:
    """Точное совпадение в первую очередь, иначе — нормализованное (без регистра/пунктуации)."""
    if target in available:
        return target
    norm_target = re.sub(r"[^\w\s]", "", target.lower()).strip()
    for key in available:
        if re.sub(r"[^\w\s]", "", key.lower()).strip() == norm_target:
            return key
    return None


def main() -> None:
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))
    block_b = B.BlockBArtifact.model_validate_json((_CHECKPOINT_DIR / "block_b.json").read_text(encoding="utf-8"))
    raw_text = (_CHECKPOINT_DIR / "text_v_fresh.md").read_text(encoding="utf-8")

    h1_from_text, h2_bodies, faq_answers_by_q = parse_subagent_text(raw_text)

    content_rows = [r for r in block_b.skeleton if r.role == B.SkeletonSectionRole.CONTENT]
    baseline_rows = [
        r for r in block_b.skeleton
        if r.role == B.SkeletonSectionRole.BASELINE and r.heading.strip().lower() != "часто задаваемые вопросы"
    ]

    print(f"H1 из текста: {h1_from_text!r}")
    print(f"Content-H2 в Block B: {len(content_rows)}, найдено секций в тексте: {len(h2_bodies)}")

    missing = []
    for row in content_rows:
        if _match_heading(row.heading, h2_bodies) is None:
            missing.append(row.heading)
    if missing:
        raise RuntimeError(f"Не нашёл в тексте секции для этих H2 из Block B: {missing}")

    for entry in block_b.faq_outline:
        if _match_heading(entry.question, faq_answers_by_q) is None:
            raise RuntimeError(f"Не нашёл в FAQ текста ответ на вопрос: {entry.question!r}")

    for row in baseline_rows:
        if _match_heading(row.heading, h2_bodies) is None:
            raise RuntimeError(f"Не нашёл в тексте baseline-раздел: {row.heading!r}")

    print("Разметка текста на секции — OK, все H2/FAQ/baseline найдены.\n")

    # --- Контекст из Block A (те же приватные хелперы, что использует штатный Block C) ---
    main_entity = block_a.niche_config.entity_frame.main_entity
    target_query = block_a.niche_config.target.target_query
    query_words = target_query.split()

    axes = block_c_pipeline_mod._axes_from_block_a(block_a)
    axes_by_name = {a["axis_name"]: a for a in axes if isinstance(a, dict) and "axis_name" in a}
    vertex_words = block_c_pipeline_mod._core_vertex_words(block_a)
    thematic_catalog = block_c_pipeline_mod._thematic_catalog_from_block_a(block_a)
    competitor_codes = block_c_pipeline_mod._competitor_codes_from_block_a(block_a)
    all_brands, competitor_brands = block_c_pipeline_mod._brands_from_block_a(block_a)
    key_facts = block_c_pipeline_mod._key_facts_from_block_a(block_a)
    citation_rows = block_c_pipeline_mod._citation_rows_from_block_a(block_a)

    rules_lead = LWA.load_rules_slice()
    rules_audit = PAA.load_rules_slice()

    lead_writer = LWA.HeadlessLeadWriterClient()
    passage_auditor = PAA.HeadlessPassageAuditorClient()

    semantic_warnings: list[str] = []

    def _audit_passage_text(label: str, text: str) -> "PAA.SemanticAuditResult":
        result = _retry(
            lambda: passage_auditor.audit_passage(passage_text=text, rules=rules_audit),
            label=f"audit:{label}",
        )
        if not result.naturalness_ok:
            semantic_warnings.append(f"{label}: naturalness issues: {result.naturalness_issues}")
        if result.contains_antifake_marker and result.antifake_construction == "invalid":
            semantic_warnings.append(f"{label}: antifake marker invalid: {result.antifake_violation_reason}")
        return result

    # --- Lead/Title/Meta — единственный кусок, которого текст субагента не содержит вообще,
    # т.к. аутлайн его не запрашивал (см. докстринг файла) — генерируется реальным
    # lead_writer, а не придумывается эвристикой ---
    print("=== Генерирую lead/title/meta реальным lead_writer (в тексте субагента их не было) ===", flush=True)
    main_axis = max(axes, key=lambda a: a.get("impr_pct", 0), default=None)
    lead_draft = _retry(
        lambda: lead_writer.write_lead(
            main_entity=main_entity, target_query=target_query,
            main_axis_name=main_axis.get("axis_name") if main_axis else None,
            main_axis_keywords=main_axis.get("axis_keywords", []) if main_axis else [],
            key_facts=key_facts, brands=all_brands, rules=rules_lead,
        ),
        label="lead_writer",
    )
    title = counters_mod.fit_title_length(lead_draft.title_draft)
    meta_description = counters_mod.fit_meta_description_length(lead_draft.meta_description_draft)
    h1 = lead_draft.h1_draft

    main_axis_word = block_c_pipeline_mod._pick_axis_word(main_axis, vertex_words)
    main_anchor = (
        counters_mod.find_bm25tp_anchor(lead_draft.text, main_axis["axis_name"], vertex_words, main_axis_word, thematic_catalog)
        if main_axis and main_axis_word else None
    )
    lead = C.LeadPassage(
        text=lead_draft.text, contains_main_gsc_axis_anchor=main_anchor is not None,
        numbers_count=lead_draft.numbers_count, brands_count=lead_draft.brands_count,
    )
    _audit_passage_text("lead", lead_draft.text)
    print(f"Lead: {lead_draft.text}\nTitle: {title}\nMeta: {meta_description}\n", flush=True)

    # --- Content-пассажи: текст берём из субагента, семантический аудит + метрики — реальные ---
    ranked_by_impr = sorted(content_rows, key=lambda r: r.impr_pct or 0, reverse=True)
    top3_headings = {r.heading for r in ranked_by_impr[:3]}

    passage_drafts: list[tuple[B.SkeletonRow, str]] = []
    semantic_by_heading: dict[str, "PAA.SemanticAuditResult"] = {}
    for row in content_rows:
        matched = _match_heading(row.heading, h2_bodies)
        text = h2_bodies[matched]
        print(f"=== Аудит пассажа: {row.heading!r} ===", flush=True)
        semantic_by_heading[row.heading] = _audit_passage_text(row.heading, text)
        passage_drafts.append((row, text))

    # --- FAQ ---
    faq_answers: list[tuple[str, str]] = []
    for entry in block_b.faq_outline:
        matched = _match_heading(entry.question, faq_answers_by_q)
        text = faq_answers_by_q[matched]
        print(f"=== Аудит FAQ: {entry.question!r} ===", flush=True)
        _audit_passage_text(f"FAQ: {entry.question}", text)
        faq_answers.append((entry.question, text))
    faq = C.FaqBlock(questions=[C.FaqQuestion(question=q, answer=a) for q, a in faq_answers])

    # --- Baseline (Методология/Отв.игра/Источники) — без семантического аудита LLM,
    # он не входит в 7 критериев (это только content-passages/lead/FAQ) ---
    baseline_sections: list[C.BaselineSectionContent] = []
    for row in baseline_rows:
        matched = _match_heading(row.heading, h2_bodies)
        text = h2_bodies[matched]
        baseline_sections.append(
            C.BaselineSectionContent(section_type=row.heading, text=text, word_count=counters_mod.count_words(text))
        )

    # --- Полный текст страницы для цитатных групп / технических меток / антипаттернов ---
    full_text = "\n".join(
        [title, h1, meta_description, lead_draft.text]
        + [text for _, text in passage_drafts]
        + [a for _, a in faq_answers]
        + [b.text for b in baseline_sections]
    )

    citation_checks = [
        C.CitationGroupOccurrence(
            phrase=row["phrase"], impr_sum=row.get("impr_sum", 0),
            min_required=counters_mod.min_required_occurrences(row.get("impr_sum", 0)),
            found_count=counters_mod.count_citation_occurrences(full_text, row["phrase"]),
        )
        for row in citation_rows
    ]

    passages: list[C.Passage] = []
    for row, text in passage_drafts:
        sentences = counters_mod.split_sentences(text)
        atomic = counters_mod.build_atomic_answer_check(sentences[0] if sentences else text, all_brands)

        is_top3 = row.heading in top3_headings
        hook_present_countable = len(sentences) >= 2
        semantic = semantic_by_heading[row.heading]
        hook_present = hook_present_countable and semantic.hook_present and semantic.hook_quality_ok
        hook = C.HookCheck(is_required=is_top3, present=hook_present, hook_text=sentences[1] if hook_present_countable else None)

        axis = axes_by_name.get(row.gsc_axis_ref) if row.gsc_axis_ref else None
        axis_word = block_c_pipeline_mod._pick_axis_word(axis, vertex_words)
        found_anchor = (
            counters_mod.find_bm25tp_anchor(text, row.gsc_axis_ref or row.heading, vertex_words, axis_word, thematic_catalog)
            if axis and axis_word else None
        )
        bm25 = found_anchor or C.Bm25TpAnchorCheck(gsc_axis_ref=row.gsc_axis_ref or row.heading)

        thematic_env = counters_mod.find_thematic_environment(text, target_query, thematic_catalog)
        axis_keywords = axis.get("axis_keywords") if axis else None
        snippet_score = counters_mod.best_snippet_sentence_score(text, axis_keywords or query_words)
        antipattern = counters_mod.count_antipatterns(text, competitor_codes, competitor_brands)

        audit = C.PassageAuditCriteria(
            atomic_answer=atomic, hook=hook, bm25tp_anchor=bm25, citation_groups=citation_checks,
            thematic_environment=thematic_env, snippet_sentence_score=snippet_score, antipattern=antipattern,
        )
        passages.append(C.Passage(h2_ref=row.heading, formula_used=row.formula, text=text, audit=audit, canonical_predicate=None))

    strategic_places = [
        counters_mod.check_strategic_place(C.StrategicPlace.TITLE, title, query_words),
        counters_mod.check_strategic_place(C.StrategicPlace.H1, h1, query_words),
        counters_mod.check_strategic_place(C.StrategicPlace.LEAD, lead_draft.text, query_words),
        counters_mod.check_strategic_place(
            C.StrategicPlace.FIRST_H2_OF_SECTION, content_rows[0].heading if content_rows else "", query_words
        ),
        counters_mod.check_strategic_place(
            C.StrategicPlace.ONE_FAQ_ANSWER, faq_answers[0][1] if faq_answers else "", query_words
        ),
        counters_mod.check_strategic_place(C.StrategicPlace.META_DESCRIPTION, meta_description, query_words),
    ]
    technical_markers = counters_mod.check_technical_markers(full_text)
    page_level_antipattern = counters_mod.count_antipatterns(full_text, competitor_codes, competitor_brands)
    toc = block_c_pipeline_mod._build_toc(content_rows, block_a.niche_config.niche.page_type)

    block_c = C.BlockCArtifact(
        meta=C.ArtifactMeta(page_slug=PAGE_SLUG, block=PipelineBlock.C, revision=1, page_type=block_a.niche_config.niche.page_type),
        title=title, meta_description=meta_description, h1=h1,
        lead=lead, passages=passages, faq=faq, tables=[],
        antifake_markers=[], baseline_sections=baseline_sections,
        strategic_places=strategic_places, technical_markers=technical_markers,
        page_level_antipattern=page_level_antipattern, toc=toc,
    )

    gate_c = gates_mod.gate_c_to_d(block_c)
    print(f"\n=== Гейт C->D: {gate_c.status.value} — {gate_c.reason} ===")
    for p in block_c.passages:
        print(f"  Snippet Score [{p.h2_ref}]: {p.audit.snippet_sentence_score.score:.3f}")
    if semantic_warnings:
        print("Семантические предупреждения (passage_auditor):")
        for w in semantic_warnings:
            print(f"  - {w}")

    (_CHECKPOINT_DIR / "block_c_from_subagent.json").write_text(block_c.model_dump_json(indent=2), encoding="utf-8")
    print(f"Сохранено: block_c_from_subagent.json (гейт: {gate_c.status.value})")

    # --- Block D: Hallucination Audit + Mention Channels на этом же тексте ---
    print("\n=== Block D: генерирую триплеты и запускаю Hallucination Audit ===", flush=True)
    triplet_generator = TGA.HeadlessTripletGeneratorClient()
    block_d, gate_d = _retry(
        lambda: block_d_pipeline.run_block_d(
            page_slug=PAGE_SLUG, block_a=block_a, block_c=block_c, triplet_generator=triplet_generator,
        ),
        attempts=2, label="block_d",
    )
    print(f"\n=== Гейт D->E: {gate_d.status.value} — {gate_d.reason} ===")
    if gate_d.warnings:
        print("Предупреждения:")
        for w in gate_d.warnings:
            print(f"  - {w}")

    print(f"\nТриплетов: {len(block_d.triplets)}")
    print(f"Неверифицированных (UNVERIFIED): {len(block_d.unverified_triplets)}")
    for t in block_d.unverified_triplets:
        print(f"  №{t.index} [{t.heading_path}] {t.subject!r} —{t.predicate}→ {t.object!r} (PS={t.ps})")
    print(f"is_implicit главной сущности: {block_d.page_roles.is_implicit}")

    out_name = "block_d_from_subagent.json" if gate_d.status.value == "passed" else "block_d_from_subagent_FAILED.json"
    (_CHECKPOINT_DIR / out_name).write_text(block_d.model_dump_json(indent=2), encoding="utf-8")
    print(f"Сохранено: {out_name}")


if __name__ == "__main__":
    main()
