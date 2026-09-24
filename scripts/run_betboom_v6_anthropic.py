"""
Прогон projects/bk_betboom_promokod_v6 (pillar) через реальный run_pipeline.py,
но с classifier (Block A) и passage_writer (Block C) на Anthropic Claude Sonnet
(`claude -p` через headless_claude.py, лимит сессии Claude Code) вместо
OpenRouter — на аккаунте OpenRouter кончился баланс (402 Payment Required на
первом же прогоне 2026-09-20). Остальные роли ClientSet не трогаются — они уже
Headless по умолчанию в real_client_set() (см. orchestrator/production_agents.py).

Плюс повышенный лимит ретраев для Block D (5 вместо дефолтных 2 в RetryPolicy,
orchestrator/retry_policy.py): второй реальный прогон 2026-09-21 упёрся в
Hallucination Audit (правило 3.11) на фактах, которые ДЕЙСТВИТЕЛЬНО есть в PFS
(Block A a5_pfs), но matches_pfs() требует, чтобы вся PFS-строка или весь
Subject/Object триплета совпали как цельная подстрока — при перефразировке
LLM (напр. "10-40% от текущей стоимости пари" вместо PFS "комиссия БК 10-40%")
буквальное совпадение не находится, хотя факт верный. Это не архитектурная
дыра audit-кода (трогать его сверку не стали, см. чат 2026-09-21), а
вероятностная задача формулировки — больше попыток регенерации триплетов
увеличивает шанс, что LLM в какой-то из них сформулирует Object достаточно
близко к PFS-строке.

Запуск: cd "AI agent content" && python3 scripts/run_betboom_v6_anthropic.py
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
        "--niche-config", "projects/bk_betboom_promokod_v6/niche_config.json",
        "--page-slug", "/bk/betboom/promokod/",
        "--project-dir", "projects/bk_betboom_promokod_v6",
        "--gsc-export", "input/https___legalbet.ru_-Performance-on-Search-2026-09-14.xlsx",
        "--serp-export", "bbbold.xlsx",
        "--competitor-page", "input/Промокод1 Бетбум (BETBOOM) и другие промокоды на сегодня (СЕНТЯБРЬ 2026).mhtml",
        "--competitor-page", "input/1Промокоды БЕТ БУМ META1000 и META10 на СЕНТЯБРЬ 2026.mhtml",
        "--competitor-page", "input/Бонусы BETBOOM 2026 за регистрацию, депозит — все акции БК БетБум _ Выберу Спорт.html",
        "--competitor-page", "input/Фрибеты в бк BETBOOM (БетБумм) (Сентябрь 2026) за регистрацию без депозита_ как получить бесплатные ставки _ Выберу Спорт.html",
        "--official-source-domain", "betboom.ru",
        "--non-interactive",
    ]
    return rp.main()


if __name__ == "__main__":
    raise SystemExit(main())
