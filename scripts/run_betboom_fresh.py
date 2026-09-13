"""
Прогон "с нуля" для страницы /bk/betboom/promokod/ — в отличие от v1/v2/v3, здесь
НЕТ ни одной захардкоженной оси/заголовка/текста: Block A (оси, гэпы, заголовки
конкурентов), Block B (Skeleton) и Block C (лид, пассажи, FAQ) идут через реальные
Headless-клиенты (`claude -p`, см. agents/headless_claude.py) поверх реальных
исходных файлов (GSC-экспорт, bold-подсветки SERP, сохранённые страницы конкурентов).

Запуск: cd "AI agent content" && python3 scripts/run_betboom_fresh.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents import headless_claude as headless_claude_mod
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

from schemas import block_a as A
from schemas import block_b as B
from schemas import block_c as C
from schemas import block_d as D

_CHECKPOINT_DIR = _ROOT / "scripts" / "_betboom_fresh_checkpoints"
_CHECKPOINT_DIR.mkdir(exist_ok=True)


def _retry(fn, *, attempts: int = 2, label: str = ""):
    """CLI-вызов иногда падает разово (пустой stderr, код 1) — повтор без изменения логики."""
    last_exc = None
    for i in range(attempts):
        try:
            return fn()
        except headless_claude_mod.HeadlessClaudeError as exc:
            last_exc = exc
            print(f"  [{label}] попытка {i + 1}/{attempts} упала: {exc}", flush=True)
            time.sleep(3)
    raise last_exc


PAGE_SLUG = "/bk/betboom/promokod/"
GSC_EXPORT = _ROOT / "https___legalbet.ru_-Performance-on-Search-2026-07-27.xlsx"
SERP_EXPORT = _ROOT / "bbbold.xlsx"
OFFICIAL_SOURCE_DOMAIN = "betboom.ru"
COMPETITOR_PAGES = [
    _ROOT / "Промокод БетБум Июль 2026 — фрибет до 10000 ₽ при регистрации в БК BetBoom.mhtml",
    _ROOT / "Промокоды BetBoom на сегодня (Июль 2026)_ получить бонусы и фрибеты без депозита _ Выберу Спорт.mhtml",
    _ROOT / "Промокод Бет Бум на сегодня RBMAX - 5 фрибетов 10 000 ₽ для новых игроков.mhtml",
    _ROOT / "≡ Промокод БетБум на сегодня ИЮЛЬ 2026 – как получить, где вводить при регистрации.mhtml",
]


def _make_niche_config() -> "A.NicheConfig":
    return A.NicheConfig(
        entity_frame=A.EntityFrameConfig(
            main_entity="промокод бетбум", entity_type="продукт",
            trigger="поиск промокода перед регистрацией", context="YMYL-ниша беттинга",
        ),
        niche=A.NicheMeta(
            vertical="беттинг", is_ymyl=True, product_pivot=A.ProductPivot.PROMOKOD,
            use_bold_anchor_overlay=True,
            page_type=A.PageType.HUB,
        ),
        target=A.TargetConfig(target_query="промокод бетбум", url_slug=PAGE_SLUG),
        inputs_available=A.InputsAvailable(
            gsc_export=True, serp_highlights=True, competitors_list=True, wordstat_export=False
        ),
    )


def run_block_a_and_b() -> tuple["A.BlockAArtifact", "B.BlockBArtifact"]:
    block_a_path = _CHECKPOINT_DIR / "block_a.json"
    if block_a_path.exists():
        print(f"=== Block A: загружаю чекпоинт {block_a_path} (не пересчитываю) ===", flush=True)
        block_a = A.BlockAArtifact.model_validate_json(block_a_path.read_text(encoding="utf-8"))
    else:
        print("=== Block A: реальные classify_axes / detect_gaps / classify_headings (headless) ===", flush=True)
        classifier = CA.HeadlessClassifierClient()
        block_a, gate_a = _retry(
            lambda: block_a_pipeline.run_block_a(
                page_slug=PAGE_SLUG, niche_config=_make_niche_config(),
                gsc_export_path=GSC_EXPORT, serp_export_path=SERP_EXPORT,
                competitor_page_paths=COMPETITOR_PAGES, classifier=classifier,
                official_source_domain=OFFICIAL_SOURCE_DOMAIN,
            ),
            label="block_a",
        )
        print(f"Block A gate: {gate_a.status.value} — {gate_a.reason}")
        if gate_a.status.value != "passed":
            raise RuntimeError(f"Block A gate не прошёл, чекпоинт не сохраняю: {gate_a.reason}")
        block_a_path.write_text(block_a.model_dump_json(indent=2), encoding="utf-8")
    if block_a.a1_gsc_axes.available:
        axes = block_a.a1_gsc_axes.data.get("axes", [])
        print(f"Найдено осей: {len(axes)}")
        for a in axes:
            print(f"  - {a.get('axis_name')!r} impr={a.get('impr_pct')}% class={a.get('class_1_4h')}")
    if block_a.a5_pfs.available:
        print("PFS (проверенные факты):")
        for r in block_a.a5_pfs.data.get("rows", []):
            print(f"  - {r.get('parameter')}: {r.get('value')}")
    if block_a.a11_gap_map.available:
        h2_proposals = block_a.a11_gap_map.data.get("h2_proposals", [])
        fact = block_a.a11_gap_map.data.get("fact_proposal")
        print(f"GAP-предложения: {len(h2_proposals)} H2" + (" + 1 факт" if fact else ""))

    block_b_path = _CHECKPOINT_DIR / "block_b.json"
    if block_b_path.exists():
        print(f"\n=== Block B: загружаю чекпоинт {block_b_path} (не пересчитываю) ===", flush=True)
        block_b = B.BlockBArtifact.model_validate_json(block_b_path.read_text(encoding="utf-8"))
    else:
        print("\n=== Block B: реальные build_content_skeleton + build_outline (headless) ===", flush=True)
        skeleton_builder = SBA.HeadlessSkeletonBuilderClient()
        outline_builder = OBA.HeadlessOutlineBuilderClient()
        block_b, gate_b = _retry(
            lambda: block_b_pipeline.run_block_b(
                page_slug=PAGE_SLUG, block_a=block_a, skeleton_builder=skeleton_builder,
                outline_builder=outline_builder,
            ),
            label="block_b",
        )
        print(f"Block B gate: {gate_b.status.value} — {gate_b.reason}")
        print(f"Skeleton rows (для разбора, даже если гейт не прошёл): {len(block_b.skeleton)}")
        for row in block_b.skeleton:
            print(f"  - [{row.role.value}] {row.heading!r} axis={getattr(row, 'gsc_axis_ref', None)!r} formula={getattr(row, 'formula', None)}")
            if getattr(row, "content_brief", None):
                print(f"      brief: {row.content_brief!r} facts={row.must_use_facts}")
        print(f"FAQ outline: {len(block_b.faq_outline)} вопросов")
        for entry in block_b.faq_outline:
            print(f"  - {entry.question!r} | brief: {entry.content_brief!r} facts={entry.must_use_facts}")
        if gate_b.status.value != "passed":
            raise RuntimeError(f"Block B gate не прошёл, чекпоинт не сохраняю: {gate_b.reason}")
        block_b_path.write_text(block_b.model_dump_json(indent=2), encoding="utf-8")
        return block_a, block_b
    print(f"Skeleton rows: {len(block_b.skeleton)}")
    for row in block_b.skeleton:
        print(f"  - [{row.role.value}] {row.heading} (formula={getattr(row, 'formula', None)})")

    return block_a, block_b


def run_block_c_stage(block_a: "A.BlockAArtifact", block_b: "B.BlockBArtifact"):
    block_c_path = _CHECKPOINT_DIR / "block_c.json"
    if block_c_path.exists():
        print(f"\n=== Block C: загружаю чекпоинт {block_c_path} (не пересчитываю) ===", flush=True)
        block_c = C.BlockCArtifact.model_validate_json(block_c_path.read_text(encoding="utf-8"))
    else:
        print("\n=== Block C: реальные write_lead / write_passage / audit_passage (headless) ===", flush=True)
        lead_writer = LWA.HeadlessLeadWriterClient()
        passage_writer = PWA.HeadlessPassageWriterClient()
        passage_auditor = PAA.HeadlessPassageAuditorClient()
        editor = EDA.HeadlessEditorClient()
        coverage_analyst = CCA.HeadlessCompetitorCoverageClient()
        block_c, gate_c = _retry(
            lambda: block_c_pipeline.run_block_c(
                page_slug=PAGE_SLUG, block_a=block_a, block_b=block_b,
                lead_writer=lead_writer, passage_writer=passage_writer, passage_auditor=passage_auditor,
                editor=editor, coverage_analyst=coverage_analyst,
            ),
            attempts=2, label="block_c",
        )
        print(f"Block C gate: {gate_c.status.value} — {gate_c.reason}")
        if gate_c.status.value == "passed":
            block_c_path.write_text(block_c.model_dump_json(indent=2), encoding="utf-8")
        else:
            print("Гейт не пройден — чекпоинт не сохраняю, но текст ниже всё равно печатаю для разбора.")
        if gate_c.warnings:
            print("Предупреждения:")
            for w in gate_c.warnings:
                print(f"  - {w}")

    print(f"\nTitle: {block_c.title}")
    print(f"H1: {block_c.h1}")
    print(f"Meta: {block_c.meta_description}")
    print(f"\nLead:\n{block_c.lead.text}")
    for p in block_c.passages:
        print(f"\n## {p.h2_ref}\n{p.text}")
    print("\n## FAQ")
    for q in block_c.faq.questions:
        print(f"\n### {q.question}\n{q.answer}")
    for b in block_c.baseline_sections:
        print(f"\n## [{b.section_type}]\n{b.text}")

    return block_c


def run_block_d_stage(block_a: "A.BlockAArtifact", block_c: "C.BlockCArtifact"):
    block_d_path = _CHECKPOINT_DIR / "block_d.json"
    if block_d_path.exists():
        print(f"\n=== Block D: загружаю чекпоинт {block_d_path} (не пересчитываю) ===", flush=True)
        block_d = D.BlockDArtifact.model_validate_json(block_d_path.read_text(encoding="utf-8"))
    else:
        print("\n=== Block D: реальный generate_triplets, по вызову на content-H2 (headless) ===", flush=True)
        triplet_generator = TGA.HeadlessTripletGeneratorClient()
        block_d, gate_d = _retry(
            lambda: block_d_pipeline.run_block_d(
                page_slug=PAGE_SLUG, block_a=block_a, block_c=block_c, triplet_generator=triplet_generator,
            ),
            attempts=2, label="block_d",
        )
        print(f"Block D gate: {gate_d.status.value} — {gate_d.reason}")
        if gate_d.warnings:
            print("Предупреждения:")
            for w in gate_d.warnings:
                print(f"  - {w}")
        if gate_d.status.value == "passed":
            block_d_path.write_text(block_d.model_dump_json(indent=2), encoding="utf-8")
        else:
            # Сохраняю даже при провале — для разбора причины без повторного платного
            # прогона; отдельный файл, чтобы не перепутать с "прошедшим" чекпоинтом.
            (_CHECKPOINT_DIR / "block_d_FAILED.json").write_text(
                block_d.model_dump_json(indent=2), encoding="utf-8"
            )
            print("Гейт не пройден — чекпоинт сохранён как block_d_FAILED.json для разбора.")

    print(f"\nТриплетов: {len(block_d.triplets)}")
    print(f"Неверифицированных: {len(block_d.unverified_triplets)}")
    print(f"High-PS без mention channels: {len(block_d.high_ps_triplets_missing_channels)}")
    print(f"is_implicit: {block_d.page_roles.is_implicit}")
    for t in block_d.triplets:
        print(
            f"  №{t.index} [{t.triplet_type.value}] {t.subject!r} —{t.predicate}→ {t.object!r} "
            f"| MID={t.mid} KG={t.kg_category} | PS={t.ps} status={t.status.value} "
            f"verified={t.verified_source.value if t.verified_source else None} "
            f"channels={[c.value for c in t.mention_channels]}"
        )

    return block_d


if __name__ == "__main__":
    _block_a, _block_b = run_block_a_and_b()
    _block_c = run_block_c_stage(_block_a, _block_b)
    run_block_d_stage(_block_a, _block_c)
