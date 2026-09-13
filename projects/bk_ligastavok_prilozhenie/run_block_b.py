"""
Block B для /shkola-bettinga/prilozhenie-liga-stavok-skachat-na-android-i-ios/
(Лига Ставок, мобильное приложение).

Как и в прогоне BetCity, Skeleton НЕ строится skeleton_builder_agent.py с нуля —
структура H2/H3 буквально следует клиентскому ТЗ (input/Untitled document (2).docx),
поэтому skeleton_builder = StubSkeletonBuilderClient с зафиксированными строками.
outline_builder (content_brief / must_use_facts на каждый H2) — реальный вызов.

Отличия от ТЗ:
  - добавлена вводная DEFINITIONAL строка «Мобильное приложение Лига Ставок: что
    это и зачем скачивать» — правило V4 (5.1e) требует >=1 DEFINITIONAL H2, в ТЗ
    его нет;
  - добавлена «Преимущества и недостатки приложения Лига Ставок» — ТЗ прямо
    требует расширить блок плюсов/минусов (5-7 плюсов, 2-3 недостатка);
  - «Ответственная игра» из ТЗ НЕ включена отдельной строкой — baseline_builder.py
    добавляет её сам для is_ymyl + беттинг (иначе EXACT duplicate heading).

Запуск: cd "AI agent content" && python3 projects/bk_ligastavok_prilozhenie/run_block_b.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_b import skeleton_builder_agent as SBA
from agents.block_b import outline_builder_agent as OBA
from agents.block_b import pipeline as block_b_pipeline
from fact_library import generator_feed as gf

from schemas import block_a as A

_PROJECT_DIR = Path(__file__).resolve().parent
_CHECKPOINT_DIR = _PROJECT_DIR / "checkpoints"
PAGE_SLUG = "/shkola-bettinga/prilozhenie-liga-stavok-skachat-na-android-i-ios/"

# Осевые имена — буквально из checkpoints/block_a.json (реальный classify_axes).
_AX_ANDROID = "андроид"
_AX_VERSION = "версия"
_AX_MOBILE = "мобильная"
_AX_REG = "регистрация"
_AX_IOS = "iOS/телефон"

_CONTENT_ROWS = [
    SBA.SkeletonContentRow(
        heading="Мобильное приложение Лига Ставок: что это и зачем скачивать",
        level="H2", fanout_axis_type="definitional", formula="F2", gsc_axis_ref=None,
    ),
    SBA.SkeletonContentRow(
        # 'андроид' = GLOBAL_TOPIC (block_a) — по V1 нельзя вешать на H2, это тема всей
        # страницы; слово 'андроид' и так попадёт в этот H2 естественно.
        heading="Как скачать Лига Ставок на Андроид",
        level="H2", fanout_axis_type="procedural", formula="F1", gsc_axis_ref=None,
    ),
    SBA.SkeletonContentRow(
        heading="Минимальные системные требования для приложения Лига Ставок на Android",
        level="H3", fanout_axis_type="restrictive", formula="F3", gsc_axis_ref=_AX_VERSION,
    ),
    SBA.SkeletonContentRow(
        heading="Как скачать Лига Ставок на Айфон",
        level="H2", fanout_axis_type="procedural", formula="F1", gsc_axis_ref=_AX_IOS,
    ),
    SBA.SkeletonContentRow(
        heading="Системные требования приложения Лига Ставок для iOS",
        level="H3", fanout_axis_type="restrictive", formula="F3", gsc_axis_ref=None,
    ),
    SBA.SkeletonContentRow(
        heading="Вход и регистрация в приложении Лига Ставок",
        level="H2", fanout_axis_type="procedural", formula="F1", gsc_axis_ref=_AX_REG,
    ),
    SBA.SkeletonContentRow(
        heading="Бонусы за регистрацию в мобильном приложении Лига Ставок",
        level="H3", fanout_axis_type="restrictive", formula="F3", gsc_axis_ref=None,
    ),
    SBA.SkeletonContentRow(
        heading="Функционал приложения Лига Ставок",
        level="H2", fanout_axis_type="quantitative", formula="F8", gsc_axis_ref=None,
    ),
    SBA.SkeletonContentRow(
        heading="Преимущества и недостатки приложения Лига Ставок",
        level="H2", fanout_axis_type="trust", formula="F8", gsc_axis_ref=None,
    ),
    SBA.SkeletonContentRow(
        heading="Приложение Лига Ставок VS мобильная версия сайта",
        level="H2", fanout_axis_type="comparative", formula="F7", gsc_axis_ref=_AX_MOBILE,
    ),
    SBA.SkeletonContentRow(
        heading="Как пополнить счёт и вывести средства в приложении Лига Ставок",
        level="H2", fanout_axis_type="procedural", formula="F3", gsc_axis_ref=None,
    ),
    SBA.SkeletonContentRow(
        heading="Проблемы и решения при использовании приложения Лига Ставок",
        level="H2", fanout_axis_type="conditional", formula="F5", gsc_axis_ref=None,
    ),
    SBA.SkeletonContentRow(
        heading="Как обновить приложение Лига Ставок",
        level="H2", fanout_axis_type="procedural", formula="F1", gsc_axis_ref=None,
    ),
    SBA.SkeletonContentRow(
        heading="Вывод: стоит ли скачивать приложение Лига Ставок",
        level="H2", fanout_axis_type="next_step", formula="F9", gsc_axis_ref=None,
    ),
]


def main() -> None:
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))

    # pfs_builder на этой странице выдал промокоды сторонних БК (BETBOOM/DRAGONS2627 —
    # ровно тот leak, о котором предупреждает его докстринг: это НЕ промо-страница).
    # Заменяем a5_pfs фактами из фактовой библиотеки — они и есть ground truth здесь.
    sec = gf.as_a5_pfs_section("betting", "Лига Ставок", limit=30)
    block_a.a5_pfs = A.FlexibleSection(available=sec["available"], source=sec["source"], data=sec["data"])
    print(f"a5_pfs заменён фактами библиотеки: {len(sec['data']['rows'])} строк", flush=True)

    print("=== Block B (Лига Ставок): Skeleton = граф H2/H3 из ТЗ (Stub) + outline (Headless, реальный вызов) ===", flush=True)

    skeleton_builder = SBA.StubSkeletonBuilderClient(result=SBA.SkeletonBuildResult(rows=_CONTENT_ROWS))
    outline_builder = OBA.HeadlessOutlineBuilderClient()

    block_b, gate_b = block_b_pipeline.run_block_b(
        page_slug=PAGE_SLUG, block_a=block_a, skeleton_builder=skeleton_builder, outline_builder=outline_builder,
    )

    print(f"\nBlock B gate: {gate_b.status.value} — {gate_b.reason}")
    for w in gate_b.warnings:
        print(f"  warn: {w}")

    print(f"\nSkeleton rows ({len(block_b.skeleton)}):")
    for row in block_b.skeleton:
        print(f"  - [{row.role.value}] ({row.level.value}) {row.heading!r} axis={row.gsc_axis_ref!r} "
              f"formula={row.formula.value if row.formula else None}")
        if row.must_use_facts:
            print(f"      facts: {row.must_use_facts!r}")

    print(f"\nFAQ outline ({len(block_b.faq_outline)}):")
    for entry in block_b.faq_outline:
        print(f"  - {entry.question!r}")

    v = block_b.validation
    print("\n--- Validation V1-V4 ---")
    print(f"V1 invalid: {[r.heading for r in v.v1_results if not r.is_valid]}")
    print(f"V2 uncovered: {[a.axis_name for a in v.v2_axis_coverage if a.covered_by is None]}")
    print(f"V3 uncovered KEEP_CONVERSION: {[a.axis_name for a in v.v3_keep_conversion_coverage if a.covered_by is None]}")
    print(f"V4: {v.v4_structural_balance}")
    print(f"Exact duplicate headings: {block_b.exact_duplicate_headings}")

    out_path = _CHECKPOINT_DIR / "block_b.json"
    out_path.write_text(block_b.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nСохранено: {out_path} (гейт: {gate_b.status.value})")


if __name__ == "__main__":
    main()
