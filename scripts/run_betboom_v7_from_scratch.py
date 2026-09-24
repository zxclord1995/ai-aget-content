"""
Прогон projects/bk_betboom_promokod_v7 (pillar) — ПОЛНОСТЬЮ с нуля, без
переиспользования чекпойнтов bk_betboom_promokod_v6 (2026-09-20/21, см.
RETRIES_SUMMARY.md в той папке): новый project-dir, ни одного файла на диске
под checkpoints/ до старта — все блоки A-E считаются реальными LLM-вызовами
заново, без ручных правок текста поверх готового Block C.

Отличия от run_betboom_v6_anthropic.py:
1. classifier/passage_writer — Anthropic Claude Sonnet (claude-sonnet-5) через
   `claude -p`, не OpenRouter (баланс OpenRouter кончился 2026-09-20).
2. rules/block_c_rules.md пополнен правилом 2.8d (2026-09-21, по итогам этого
   же прогона v6): числовой факт из key_facts/PFS переносить в пассаж ДОСЛОВНО
   (тот же токен "число+единица"), не переформулировать в новую конструкцию —
   иначе Hallucination Audit (3.11) не может подтвердить правильный по сути
   факт из-за буквальной substring-проверки. Это правка ПРАВИЛ (промпта
   агента), не кода валидатора — цель снизить частоту эскалаций Block D,
   которые в v6 были единственной причиной 4 из 5 повторных прогонов.
3. Лимит ретраев Block D поднят до 5 (см. docstring run_betboom_v6_anthropic.py) —
   как разумный запас, а не как замена правки rules (п.2).

Известное отдельное ограничение среды (не чинится этим скриптом): у проекта
не принят trust-диалог `claude` CLI (`hasTrustDialogAccepted: false` в
~/.claude.json) — 2026-09-21 это один раз уронило фоновый `claude -p` при
регенерации Block C с кодом 1 ("workspace has not been trusted"). Изменение
этого файла — самомодификация настроек Claude Code, агенту делать нельзя
(заблокировано classifier'ом), нужно ручное действие оператора (принять
диалог интерактивно один раз, либо руками выставить flag). Скрипт всё равно
запускается — сбой этого рода не гарантирован на каждом вызове (проявился
один раз за ~30+ вызовов claude -p в этом прогоне), но если появится снова —
это оно, не баг пайплайна.

Запуск: cd "AI agent content" && python3 scripts/run_betboom_v7_from_scratch.py
"""

from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_a import classifier_agent as CA
from agents.block_c import passage_writer_agent as PWA
from orchestrator import production_agents as PA
from orchestrator import state_machine as SM
from orchestrator.retry_policy import RetryPolicy

import scripts.run_pipeline as rp

_SONNET = "claude-sonnet-5"
_BLOCK_D_MAX_RETRIES = 5


def _anthropic_client_set() -> PA.ClientSet:
    base = PA.real_client_set()
    return dataclasses.replace(
        base,
        classifier=CA.HeadlessClassifierClient(model=_SONNET),
        passage_writer=PWA.HeadlessPassageWriterClient(model=_SONNET),
    )


_orig_state_machine_init = SM.StateMachine.__init__


def _patched_state_machine_init(self, **kwargs):
    kwargs.setdefault("retry_policy", RetryPolicy(max_retries_per_block=_BLOCK_D_MAX_RETRIES))
    _orig_state_machine_init(self, **kwargs)


def main() -> int:
    rp.real_client_set = _anthropic_client_set  # type: ignore[assignment]
    SM.StateMachine.__init__ = _patched_state_machine_init  # type: ignore[method-assign]
    sys.argv = [
        "run_pipeline.py",
        "--niche-config", "projects/bk_betboom_promokod_v7/niche_config.json",
        "--page-slug", "/bk/betboom/promokod/",
        "--project-dir", "projects/bk_betboom_promokod_v7",
        "--gsc-export", "input/https___legalbet.ru_-Performance-on-Search-2026-09-14.xlsx",
        "--serp-export", "bbbold.xlsx",
        "--competitor-page", "input/Промокод1 Бетбум (BETBOOM) и другие промокоды на сегодня (СЕНТЯБРЬ 2026).mhtml",
        "--competitor-page", "input/1Промокоды БЕТ БУМ META1000 и META10 на СЕНТЯБРЬ 2026.mhtml",
        "--competitor-page", "input/Бонусы BETBOOM 2026 за регистрацию, депозит — все акции БК БетБум _ Выберу Спорт.html",
        "--competitor-page", "input/Фрибеты в бк BETBOOM (БетБумм) (Сентябрь 2026) за регистрацию без депозита_ как получить бесплатные ставки _ Выберу Спорт.html",
        "--competitor-page", "input/Бонусы BetBoom (Бет Бум) 2026 за регистрацию без депозита.html",
        "--official-source-domain", "betboom.ru",
        "--non-interactive",
    ]
    return rp.main()


if __name__ == "__main__":
    raise SystemExit(main())
