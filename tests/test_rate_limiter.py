"""
Тесты agents/rate_limiter.py: no-op при выключении, RPM-окно и лимит
параллелизма через общий файл-замок, освобождение слота.

Запуск: cd "AI agent content" && python3 -m pytest tests/test_rate_limiter.py -v
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents import rate_limiter as rl


@pytest.fixture(autouse=True)
def _isolated_state(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_RATELIMIT_DIR", str(tmp_path))
    monkeypatch.delenv("LLM_RATELIMIT_DISABLE", raising=False)
    for k in list(rl.os.environ):
        if k.startswith(("LLM_RPM_", "LLM_MAX_CONCURRENCY_")):
            monkeypatch.delenv(k, raising=False)
    yield


def test_disabled_is_noop(monkeypatch):
    monkeypatch.setenv("LLM_RATELIMIT_DISABLE", "1")
    t0 = time.monotonic()
    with rl.throttle("anthropic", rpm=1, concurrency=1):
        with rl.throttle("anthropic", rpm=1, concurrency=1):  # вложенно бы заблокировалось, если не no-op
            pass
    assert time.monotonic() - t0 < 0.5


def test_zero_limits_is_noop():
    with rl.throttle("someacct", rpm=0, concurrency=0):
        pass  # не бросает, не ждёт


def test_rpm_window_delays_second_call(monkeypatch):
    monkeypatch.setattr(rl, "_WINDOW_S", 1.0)
    monkeypatch.setattr(rl, "_POLL_S", 0.05)
    with rl.throttle("acctrpm", rpm=1, concurrency=0):
        pass
    t0 = time.monotonic()
    with rl.throttle("acctrpm", rpm=1, concurrency=0):
        pass
    assert time.monotonic() - t0 >= 0.8  # ждал освобождения окна ~1с


def test_concurrency_slot_released_after_context():
    for _ in range(3):
        with rl.throttle("acctcc", rpm=0, concurrency=1):
            pass  # если слот не освобождался — второй проход завис бы до таймаута
    state_file = Path(rl.os.environ["LLM_RATELIMIT_DIR"]) / "acctcc.lock"
    import json

    assert json.loads(state_file.read_text())["active"] == []


def test_acquire_timeout_raises(monkeypatch):
    monkeypatch.setattr(rl, "_ACQUIRE_TIMEOUT_S", 0.3)
    monkeypatch.setattr(rl, "_POLL_S", 0.05)
    with rl.throttle("acctto", rpm=0, concurrency=1):
        with pytest.raises(rl.RateLimitTimeout):
            with rl.throttle("acctto", rpm=0, concurrency=1):
                pass


def test_env_overrides_limits(monkeypatch):
    monkeypatch.setenv("LLM_RPM_ANTHROPIC", "7")
    monkeypatch.setenv("LLM_MAX_CONCURRENCY_ANTHROPIC", "3")
    assert rl._limits("anthropic", None, None) == (7, 3)
    # явный аргумент важнее env
    assert rl._limits("anthropic", 1, 1) == (1, 1)
