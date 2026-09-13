"""
Block B для /shkola-bettinga/mobilnoe-prilozhenie-bk-betcity-gde-skachat-i-kak-delat-stavki/
(BetCity, мобильное приложение).

В отличие от winline/legalbet-прогонов, Skeleton здесь НЕ строит
skeleton_builder_agent.py (LLM) с нуля из осей A.1 — по прямому требованию
пользователя структура H2/H3 буквально повторяет клиентский бриф (реальное ТЗ
legalbet.ru для страницы Winline, переиспользованное для BetCity: тот же граф
заголовков и авторские инструкции по секциям, только бренд заменён). Поэтому
skeleton_builder = StubSkeletonBuilderClient(...) с зафиксированными строками
(см. _CONTENT_ROWS ниже), а не HeadlessSkeletonBuilderClient.

Единственное отличие от буквального брифа Winline: добавлена одна вводная
DEFINITIONAL строка "Мобильное приложение бетсити: что это и зачем его
скачивать", которой в брифе Winline не было. Причина двойная: (1) правило V4
(5.1e) требует >=1 DEFINITIONAL H2 в Skeleton — в брифе Winline его не было
вообще ни явно, ни неявно; (2) она даёт естественную точку покрытия для
CORE-оси A.1 (44.44% impr — самая тяжёлая ось, "скачать"+"бетсити"), которую
больше НИКУДА естественно не приткнуть без искажения смысла остальных H2.
Без этой строки гейт B->C падал бы на V4 (нет DEFINITIONAL) — это правка
контента/структуры под требование гейта, а не правка гейта (соответствует
принципу задачи: "не патчи гейт — патчи вход").

"Ответственная игра" из брифа Winline НЕ включена как отдельная content-строка:
baseline_builder.py уже добавляет её автоматически для is_ymyl+вертикаль
беттинг (правило 5.1d) — включение её вручную создало бы EXACT duplicate
heading и завалило бы тест 1.5 (дубли), см. agents/block_b/baseline_builder.py.

product_pivot=NONE (см. run_block_a.py) => baseline_builder НЕ добавляет
автоматически "Сравнение X с другими вариантами"/"Преимущества и недостатки
X"/"Служба поддержки и контакты"/"Когда не стоит брать"/"Таблицу сценариев
выбора" (правила 5.1f/5.1h — эти правила рассчитаны на promo/bonus-пивот,
не на приложение). Вместо них здесь ЯВНО включены как content-строки два
раздела, которые бриф Winline требовал текстуально: "Преимущества и
недостатки приложения бетсити" (в брифе — вводная ремарка про блок плюсов/
минусов) и "Приложение бетсити VS Мобильная версия сайта" (в брифе — прямой H2
"Приложение [BK] VS Мобильная версия"). "Проблемы и решения" в брифе сам
включает контакты поддержки текстом — отдельная секция "Служба поддержки"
не добавлена, чтобы не дублировать.

ИЗВЕСТНОЕ ОГРАНИЧЕНИЕ гейта B->C (V4, см. run_block_a.py и итоговый отчёт):
keep_conversion_count будет 0 (норма 1-2), потому что ни одна ось никогда не
получает class_1_4h=KEEP_CONVERSION — эта классификация (agents/block_a/
axis_matrix.py) требует competitor_coverage_n, который в принципе не считается
без a6_csm (нет сохранённых конкурентных страниц под BetCity). Это объективная
нехватка данных, не баг Block B/гейта — гейт B->C ожидаемо укажет на этот один
пункт как FAILED, остальные V1-V3 и test 1.5 пройдут.

Запуск: cd "AI agent content" && python3 projects/bk_betcity_mobilnoe_prilozhenie/run_block_b.py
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

from schemas import block_a as A

_PROJECT_DIR = Path(__file__).resolve().parent
_CHECKPOINT_DIR = _PROJECT_DIR / "checkpoints"
PAGE_SLUG = "/shkola-bettinga/mobilnoe-prilozhenie-bk-betcity-gde-skachat-i-kak-delat-stavki/"

# Осевые имена — буквально скопированы из checkpoints/block_a.json (реальный
# живой вызов classify_axes, см. run_block_a.py) — НЕ перевычисляются здесь,
# чтобы не зависеть от недетерминизма повторного LLM-вызова.
_AXIS_CORE = "CORE (бренд + скачать/приложение, включая опечатки и синонимы бренда)"
_AXIS_ANDROID = "андроид"
_AXIS_OFFICIAL = "официальный сайт"
_AXIS_FREE = "бесплатно"

_CONTENT_ROWS = [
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


def main() -> None:
    block_a = A.BlockAArtifact.model_validate_json((_CHECKPOINT_DIR / "block_a.json").read_text(encoding="utf-8"))

    print("=== Block B (BetCity): Skeleton = буквальный граф H2/H3 из брифа (StubSkeletonBuilderClient) "
          "+ outline (HeadlessOutlineBuilderClient, реальный вызов) ===", flush=True)

    skeleton_builder = SBA.StubSkeletonBuilderClient(result=SBA.SkeletonBuildResult(rows=_CONTENT_ROWS))
    outline_builder = OBA.HeadlessOutlineBuilderClient()

    block_b, gate_b = block_b_pipeline.run_block_b(
        page_slug=PAGE_SLUG, block_a=block_a, skeleton_builder=skeleton_builder, outline_builder=outline_builder,
    )

    print(f"\nBlock B gate: {gate_b.status.value} — {gate_b.reason}")
    if gate_b.warnings:
        print("Предупреждения:")
        for w in gate_b.warnings:
            print(f"  - {w}")

    print(f"\nSkeleton rows ({len(block_b.skeleton)}):")
    for row in block_b.skeleton:
        print(f"  - [{row.role.value}] ({row.level.value}) {row.heading!r} axis={row.gsc_axis_ref!r} "
              f"formula={row.formula.value if row.formula else None} fanout={row.fanout_axis_type.value if row.fanout_axis_type else None}")
        if row.content_brief:
            print(f"      brief: {row.content_brief!r}")
        if row.must_use_facts:
            print(f"      facts: {row.must_use_facts!r}")

    print(f"\nFAQ outline ({len(block_b.faq_outline)}):")
    for entry in block_b.faq_outline:
        print(f"  - {entry.question!r}: {entry.content_brief!r}")

    v = block_b.validation
    print("\n--- Validation V1-V4 ---")
    print(f"V1 invalid: {[r.heading for r in v.v1_results if not r.is_valid]}")
    print(f"V2 uncovered: {[a.axis_name for a in v.v2_axis_coverage if a.covered_by is None]}")
    print(f"V3 uncovered: {[a.axis_name for a in v.v3_keep_conversion_coverage if a.covered_by is None]}")
    print(f"V4: {v.v4_structural_balance}")
    print(f"Exact duplicate headings: {block_b.exact_duplicate_headings}")

    out_path = _CHECKPOINT_DIR / "block_b.json"
    out_path.write_text(block_b.model_dump_json(indent=2), encoding="utf-8")
    print(f"\nСохранено: {out_path} (гейт: {gate_b.status.value})")


if __name__ == "__main__":
    main()
