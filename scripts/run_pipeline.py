#!/usr/bin/env python3
"""
scripts/run_pipeline.py — единая точка входа для прогона пайплайна A->B->C->D->E
через РЕАЛЬНЫЙ orchestrator/state_machine.py (не мимо него, как все существующие
scripts/run_end_to_end_*.py и projects/*/run_block_*.py — те остаются как есть,
это дополнительный, а не заменяющий их путь).

Отвечает на два требования, которых не было ни у одного прежнего прогона:
  1) Реальный StateMachine ведёт прогон (гейты/ретраи/журнал/чекпойнты — через
     orchestrator/production_agents.py, не инлайновый if/elif в скрипте).
  2) Пайплайн реально спрашивает оператора, когда есть что спросить: недостающие
     поля niche_config, незакрытые [TODO]-маркеры в тексте перед публикацией,
     факты высокого риска из Human Gate (block_e.consensus_check) — вместо того,
     чтобы падать с ValidationError, молча публиковать текст с [TODO] или терять
     решение ревьюера (см. докстрин human_review/queue.py про resolve()).

Пример:
  python3 scripts/run_pipeline.py \\
    --niche-config projects/my_project/niche_config.json \\
    --page-slug "/some/slug/" --project-dir projects/my_project \\
    --gsc-export projects/my_project/input/gsc_export.xlsx \\
    --competitor-page projects/my_project/input/competitor1.html

Смоук-тест без сети/ключей (проверяет только проводку, не качество контента):
  python3 scripts/run_pipeline.py --stub-clients --non-interactive --allow-todo-markers \\
    --niche-config <fixture>.json --page-slug /test/ --project-dir /tmp/smoke
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pydantic

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from schemas import block_a as A
from schemas import block_c as C
from schemas import block_e as E
from schemas.common import GateStatus, PageType, PipelineBlock

from agents import preflight as preflight_mod
from orchestrator import gates as gates_mod
from orchestrator.artifact_store import FileArtifactStore
from orchestrator.journal import FileTransitionJournal
from orchestrator.operator_io import (
    InteractiveOperatorPrompt,
    NonInteractiveOperatorPrompt,
    OperatorInputRequired,
    OperatorPrompt,
)
from orchestrator.production_agents import (
    make_runners, real_client_set, headless_client_set, stub_client_set, ProjectPaths,
)
from orchestrator.retry_policy import RetryPolicy
from orchestrator.state_machine import PipelineRunStatus, StateMachine

from human_review.queue import FileHumanReviewQueue

from fact_library.normalize import slugify as _fl_slugify

from integrations.cms_publish_client import InMemoryCmsPublishClient
from integrations.docx_export import save_block_c_docx
from integrations.publication_journal import InMemoryPublicationJournal
from integrations.publish_pipeline import PublicationOutcome, run_publication


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--niche-config", required=True, type=Path, help="Путь к niche_config.json")
    p.add_argument("--page-slug", required=True)
    p.add_argument("--project-dir", required=True, type=Path)
    p.add_argument("--gsc-export", type=Path, default=None)
    p.add_argument("--serp-export", type=Path, default=None)
    p.add_argument("--competitor-page", action="append", type=Path, default=[], dest="competitor_pages")
    p.add_argument("--official-source-domain", default=None)
    p.add_argument(
        "--own-domain", default=None,
        help="Домен сайта-публикатора (напр. legalbet.ru) — исключается из живого SERP-харвеста "
             "(У1/exclude_own_urls), чтобы модель не училась на собственном ранее опубликованном выводе.",
    )
    p.add_argument("--stub-clients", action="store_true", help="Без сети/ключей — только смоук-тест проводки")
    p.add_argument(
        "--max-retries", type=int, default=0,
        help=(
            "Сколько автоматических ретраев на блок разрешено ДО эскалации (по умолчанию 0 — "
            "оператор 2026-09-21 попросил не ретраить без его присутствия: первый же провал "
            "гейта останавливает прогон, дальше решение принимает человек, не retry_policy). "
            "Поставить >=1, если нужен старый режим автоматических ретраев."
        ),
    )
    p.add_argument(
        "--allow-degraded-serp", action="store_true",
        help=(
            "Явно разрешить старт Block A без живого XMLRIVER (сервис на обслуживании/недоступен, "
            "а GSC-экспорт + сохранённые страницы конкурентов уже есть — оператор 2026-09-22: "
            "'начни генерить уже, сервис не работает, у тебя есть конкуренты, семантика'). "
            "block_a_runner (orchestrator/production_agents.py) и так переживает частичный сбой "
            "живого SERP best-effort — этот флаг снимает только СТАРТОВЫЙ preflight-блок, не "
            "меняет саму деградацию внутри Block A. Без флага preflight по умолчанию требует "
            "XMLRIVER, если чекпойнт Block A ещё не на диске."
        ),
    )
    p.add_argument(
        "--transport", choices=["openrouter", "headless"], default="openrouter",
        help=(
            "openrouter (по умолчанию) — classifier и passage_writer через OpenRouter (OPENROUTER_API_KEY). "
            "headless — те же роли через `claude -p` (лимит сессии/подписки Claude Code, не OpenRouter-биллинг) "
            "на случай, если OPENROUTER_API_KEY не оплачен/недоступен."
        ),
    )
    p.add_argument("--non-interactive", action="store_true", help="Никогда не спрашивать оператора — падать/блокироваться вместо этого")
    p.add_argument("--allow-todo-markers", action="store_true", help="Не блокировать публикацию из-за [TODO] (для смоук-тестов)")
    p.add_argument("--reviewer", default="seo.advert21@gmail.com", help="Кто резолвит Human Gate записи")
    p.add_argument(
        "--stop-after-block", choices=["A", "B", "C", "D"], default=None,
        help=(
            "Остановить прогон после того, как этот блок реально пройдёт свой гейт — "
            "следующий блок не запускается вообще (ни одного вызова раннера/LLM). "
            "Чекпойнт остановленного блока на диске — повторный запуск БЕЗ этого флага "
            "продолжит именно с него, не с нуля. Без флага — обычный прогон до публикации."
        ),
    )
    return p.parse_args()


# ---------------------------------------------------------------------------
# niche_config: недостающие/невалидные поля -> вопрос оператору, не крэш
# ---------------------------------------------------------------------------


def _set_by_path(data: dict, loc: tuple, value: object) -> None:
    cur = data
    for key in loc[:-1]:
        if isinstance(key, int):
            # pydantic даёт int-индекс для элементов списка — здесь такого не
            # ожидаем на верхнеуровневых required-полях NicheConfig, но не падаем молча
            cur = cur[key]
        else:
            cur = cur.setdefault(key, {})
    cur[loc[-1]] = value


def _coerce(raw: str) -> object:
    """Пробуем распарсить как JSON (true/false/123/"строка") — иначе как есть."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def load_niche_config(path: Path, prompt: "OperatorPrompt", *, resolved_path: Path) -> "A.NicheConfig":
    raw = json.loads(path.read_text(encoding="utf-8"))
    while True:
        try:
            config = A.NicheConfig.model_validate(raw)
            resolved_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
            return config
        except pydantic.ValidationError as exc:
            for err in exc.errors():
                loc = err["loc"]
                question = f"niche_config: заполните {'.'.join(str(p) for p in loc)} ({err['msg']})"
                answer = prompt.ask(question)
                _set_by_path(raw, loc, _coerce(answer))


def _print_journal_tail(journal: FileTransitionJournal, page_slug: str, n: int = 6) -> None:
    history = journal.history(page_slug)
    print(f"Последние переходы журнала для {page_slug!r} (всего {len(history)}):")
    for record in history[-n:]:
        to = record.to_block.value if record.to_block else "-"
        print(
            f"  {record.from_block.value}->{to}: {record.gate_status.value}/{record.retry_decision.value} "
            f"— {record.reason}"
        )


# ---------------------------------------------------------------------------
# [TODO]-маркеры перед публикацией
# ---------------------------------------------------------------------------


def _check_todo_markers(block_c: "C.BlockCArtifact", prompt: "OperatorPrompt", *, non_interactive: bool, allow: bool) -> bool:
    """True — можно публиковать дальше, False — оператор (или non-interactive режим) остановил прогон."""
    hits = gates_mod.scan_for_todo_markers(block_c)
    if not hits:
        return True

    print(f"Найдено {len(hits)} незакрытых [TODO]-маркеров в block_c:")
    for h in hits:
        print(f"  [{h.location}] ...{h.context}...")

    if allow:
        print("--allow-todo-markers: продолжаю публикацию несмотря на [TODO].")
        return True
    if non_interactive:
        print("--non-interactive без --allow-todo-markers: отказываюсь публиковать с незакрытыми [TODO].")
        return False
    return prompt.confirm(
        f"Всё равно опубликовать эту ревизию с {len(hits)} незакрытыми [TODO]?", default=False
    )


# ---------------------------------------------------------------------------
# Human Gate (Block E, факты высокого риска)
# ---------------------------------------------------------------------------


def _drain_human_review(
    *,
    queue: FileHumanReviewQueue,
    block_c: "C.BlockCArtifact",
    block_e: "E.BlockEArtifact",
    page_slug: str,
    revision: int,
    reviewer: str,
    prompt: "OperatorPrompt",
    project_dir: Path,
    page_type: "PageType" = PageType.NICHE,
    site_domain: str | None = None,
) -> int:
    pending = queue.pending()
    if not pending:
        print("Очередь ревью пуста — нечего резолвить сейчас.")
        return 2

    print(f"Human Gate: {len(pending)} фактов высокого риска ждут ручной проверки (правило 9.6b).")
    approved_facts: set[str] = set()
    for item in pending:
        print(f"\nФакт: {item.fact}\nЧто нужно сделать: {item.action_required}")
        approved = prompt.confirm("Подтвердить как проверенный факт?", default=False)
        queue.resolve(item.id, reviewer=reviewer, approved=approved)
        if approved:
            approved_facts.add(item.fact)

    if not approved_facts:
        print("Ни один факт не подтверждён — публикация остаётся заблокированной.")
        return 2

    new_rows = [
        row.model_copy(update={"verified": True}) if row.fact in approved_facts else row
        for row in block_e.consensus_check.rows
    ]
    updated_block_e = block_e.model_copy(
        update={"consensus_check": block_e.consensus_check.model_copy(update={"rows": new_rows})}
    )
    new_gate_result = gates_mod.gate_e_to_publish(updated_block_e)
    if new_gate_result.status != GateStatus.PASSED:
        print(f"После ревью гейт E->publish всё ещё не пройден: {new_gate_result.reason}")
        return 2

    return _publish(
        block_c=block_c, block_e=updated_block_e, page_slug=page_slug, revision=revision,
        gate_result=new_gate_result, review_queue=queue, project_dir=project_dir,
        page_type=page_type, site_domain=site_domain,
    )


# ---------------------------------------------------------------------------
# Публикация (переиспользует integrations/publish_pipeline.py как есть)
# ---------------------------------------------------------------------------


def _docx_filename(h1: str, *, max_words: int = 6) -> str:
    """Имя экспортного .docx по теме страницы (2026-09-22, по прямому запросу
    оператора — "BlockC.docx" не говорит, что за страница), не по фиксированному
    "BlockC.docx". Транслитерация та же, что fact_library использует для entity
    slugs — не заводим второй алфавит транслитерации ради одного места."""
    words = _fl_slugify(h1).split("_")
    return "_".join(words[:max_words]) + ".docx"


def _publish(
    *,
    block_c: "C.BlockCArtifact",
    block_e: "E.BlockEArtifact",
    page_slug: str,
    revision: int,
    gate_result: "gates_mod.GateResult",
    review_queue: FileHumanReviewQueue,
    project_dir: Path,
    page_type: "PageType" = PageType.NICHE,
    site_domain: str | None = None,
) -> int:
    cms_client = InMemoryCmsPublishClient()
    pub_journal = InMemoryPublicationJournal()
    _, outcome = run_publication(
        page_slug=page_slug, revision=revision, block_c=block_c, block_e=block_e,
        gate_result=gate_result, cms_client=cms_client, publication_journal=pub_journal,
        human_review_queue=review_queue, page_type=page_type, site_domain=site_domain,
    )
    if outcome == PublicationOutcome.PUBLISHED:
        docx_path = project_dir / "final" / _docx_filename(block_c.h1)
        save_block_c_docx(block_c, docx_path)
        # 1.7: schema_org_json_ld посчитан внутри run_publication(), но
        # InMemoryCmsPublishClient — стаб (см. CLAUDE.md, "публикация в CMS не
        # подключена") — без файла рядом с docx содержимое @graph было бы
        # невидимо оператору до реального подключения CMS.
        published = cms_client.pages.get(page_slug)
        if published is not None and published.schema_org_json_ld is not None:
            jsonld_path = docx_path.with_suffix(".jsonld.json")
            jsonld_path.write_text(
                json.dumps(published.schema_org_json_ld, ensure_ascii=False, indent=2), encoding="utf-8",
            )
            print(f"Schema.org JSON-LD: {jsonld_path}")
        print(f"Опубликовано (in-memory CMS stub — реальная CMS ещё не подключена, см. CLAUDE.md).")
        print(f"Экспорт для копирайтера/ревью: {docx_path}")
        return 0
    if outcome == PublicationOutcome.QUEUED_FOR_REVIEW:
        print("Заблокировано Human Gate — факты поставлены в очередь ревью.")
        return 2
    print("Гейт E->publish не пройден — страница не готова к публикации.")
    return 1


def main() -> int:
    args = _parse_args()
    prompt: OperatorPrompt = NonInteractiveOperatorPrompt() if args.non_interactive else InteractiveOperatorPrompt()

    project_dir: Path = args.project_dir
    project_dir.mkdir(parents=True, exist_ok=True)
    sm_dir = project_dir / "checkpoints" / "state_machine"
    artifact_store = FileArtifactStore(sm_dir)

    if not args.stub_clients:
        # Проверить окружение ДО первого реального вызова — не после того, как
        # уже потрачены Блоки A-C (реальный кейс 2026-09-15: непринятый trust-
        # диалог воркспейса обнаружился только на Блоке D). Стабы своих API не
        # трогают — им проверка не нужна.
        #
        # require_xmlriver=False, если чекпойнт Block A (rev_1) уже на диске —
        # 2026-09-21, реальный кейс: XMLRIVER временно на обслуживании (code=101),
        # но резюмируемый прогон повторно Block A не трогает вообще (см. докстринг
        # production_agents.py про _load_checkpoint) — блокировать ДЛЯ ЭТОГО
        # прогона старт из-за сервиса, который ему не нужен, нечестно по отношению
        # к самой идее резюмируемости.
        block_a_cached = artifact_store.load(args.page_slug, PipelineBlock.A, 1) is not None
        preflight_mod.preflight_or_exit(
            require_openrouter=(args.transport == "openrouter"),
            require_xmlriver=not block_a_cached and not args.allow_degraded_serp,
        )

    try:
        niche_config = load_niche_config(
            args.niche_config, prompt, resolved_path=project_dir / "niche_config.resolved.json"
        )
    except OperatorInputRequired as exc:
        print(f"niche_config неполон, а --non-interactive не даёт спросить оператора: {exc}", file=sys.stderr)
        return 1

    paths = ProjectPaths(
        project_dir=project_dir,
        gsc_export_path=args.gsc_export,
        serp_export_path=args.serp_export,
        competitor_page_paths=list(args.competitor_pages),
        official_source_domain=args.official_source_domain,
        own_domain=args.own_domain,
    )
    if args.stub_clients:
        clients = stub_client_set()
    elif args.transport == "headless":
        clients = headless_client_set()
    else:
        clients = real_client_set()

    journal = FileTransitionJournal(sm_dir / "transitions.jsonl")
    human_review_queue_path = project_dir / "checkpoints" / "human_review_queue.json"
    review_queue = FileHumanReviewQueue(human_review_queue_path)

    runners = make_runners(paths, clients, artifact_store=artifact_store)
    sm = StateMachine(
        block_a_runner=runners.block_a_runner,
        block_b_runner=runners.block_b_runner,
        block_c_runner=runners.block_c_runner,
        block_d_runner=runners.block_d_runner,
        block_e_runner=runners.block_e_runner,
        artifact_store=artifact_store,
        journal=journal,
        retry_policy=RetryPolicy(max_retries_per_block=args.max_retries),
    )

    stop_after = PipelineBlock(args.stop_after_block) if args.stop_after_block else None
    result = sm.run(args.page_slug, niche_config, stop_after_block=stop_after)
    print(f"StateMachine: status={result.status.value}, final_block={result.final_block.value}, revisions={result.revisions}")

    if result.status == PipelineRunStatus.ESCALATED:
        _print_journal_tail(journal, args.page_slug)
        return 1

    if result.status == PipelineRunStatus.PAUSED:
        print(f"Остановлено по --stop-after-block={args.stop_after_block} — чекпойнт на диске, {args.page_slug} готов к продолжению.")
        return 0

    c_rev = result.revisions[PipelineBlock.C.value]
    e_rev = result.revisions[PipelineBlock.E.value]
    block_c = C.BlockCArtifact.model_validate(artifact_store.load(args.page_slug, PipelineBlock.C, c_rev))
    block_e = E.BlockEArtifact.model_validate(artifact_store.load(args.page_slug, PipelineBlock.E, e_rev))

    if not _check_todo_markers(block_c, prompt, non_interactive=args.non_interactive, allow=args.allow_todo_markers):
        return 1

    gate_result = gates_mod.gate_e_to_publish(block_e)

    if result.status == PipelineRunStatus.READY_BLOCKED:
        if args.non_interactive:
            pending = review_queue.pending()
            print(f"ready_blocked: {len(pending)} фактов в очереди ревью ({human_review_queue_path}). Резолвится интерактивно.")
            return 2
        return _drain_human_review(
            queue=review_queue, block_c=block_c, block_e=block_e, page_slug=args.page_slug,
            revision=e_rev, reviewer=args.reviewer, prompt=prompt, project_dir=project_dir,
            page_type=niche_config.niche.page_type, site_domain=args.own_domain,
        )

    return _publish(
        block_c=block_c, block_e=block_e, page_slug=args.page_slug, revision=e_rev,
        gate_result=gate_result, review_queue=review_queue, project_dir=project_dir,
        page_type=niche_config.niche.page_type, site_domain=args.own_domain,
    )


if __name__ == "__main__":
    raise SystemExit(main())
