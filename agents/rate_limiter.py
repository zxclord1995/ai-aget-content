"""
rate_limiter.py — кросс-процессный лимит запросов и параллелизма на аккаунт
провайдера. Block C шлёт десятки вызовов подряд, run_end_to_end_* и фоновые
прогоны запускаются параллельно — «shared heavy lock» из ТЗ это про джобы, не
про API-аккаунт. Без общего для всех процессов ограничителя два одновременных
прогона легко упираются в 429/overloaded и жгут попытки цепочки моделей.

Механизм: один файл-замок на аккаунт (fcntl.flock) + JSON-состояние рядом:
  - window: список timestamp'ов за последние 60 с -> RPM;
  - active: список [pid, ts] занятых слотов -> максимум одновременных вызовов.
    Мёртвые pid и слоты старше _SLOT_TTL_S вычищаются — упавший процесс не
    держит слот вечно.

Настройка (env, иначе дефолт из _DEFAULTS, иначе безлимит):
  LLM_RPM_<ACCOUNT>              напр. LLM_RPM_ANTHROPIC=40
  LLM_MAX_CONCURRENCY_<ACCOUNT>  напр. LLM_MAX_CONCURRENCY_OPENROUTER=6
  LLM_RATELIMIT_DIR             каталог состояния (дефолт ~/.cache/ai_agent_content_llm)
  LLM_RATELIMIT_DISABLE=1        полностью выключить

Дефолты подобраны так, чтобы НЕ мешать обычному одиночному прогону и лишь
срезать набегающий параллелизм.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from pathlib import Path

try:  # POSIX; на не-POSIX лимитер становится no-op
    import fcntl

    _HAVE_FCNTL = True
except ImportError:  # pragma: no cover - Windows
    _HAVE_FCNTL = False

_WINDOW_S = 60.0
_SLOT_TTL_S = 900.0          # слот старше — считаем протёкшим от упавшего процесса
_ACQUIRE_TIMEOUT_S = 180.0   # дольше ждать смысла нет — что-то стоит колом
_POLL_S = 0.4

_DEFAULTS: dict[str, dict[str, int]] = {
    "anthropic": {"rpm": 45, "concurrency": 8},
    "openrouter": {"rpm": 60, "concurrency": 10},
}


class RateLimitTimeout(RuntimeError):
    """Не удалось получить слот за _ACQUIRE_TIMEOUT_S — вероятно, всё встало."""


def _state_dir() -> Path:
    raw = os.environ.get("LLM_RATELIMIT_DIR")
    d = Path(raw).expanduser() if raw else Path.home() / ".cache" / "ai_agent_content_llm"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _limits(account: str, rpm: int | None, concurrency: int | None) -> tuple[int, int]:
    acc = account.lower()
    env_rpm = os.environ.get(f"LLM_RPM_{acc.upper()}")
    env_cc = os.environ.get(f"LLM_MAX_CONCURRENCY_{acc.upper()}")
    default = _DEFAULTS.get(acc, {"rpm": 0, "concurrency": 0})
    resolved_rpm = rpm if rpm is not None else int(env_rpm) if env_rpm else default["rpm"]
    resolved_cc = (
        concurrency if concurrency is not None else int(env_cc) if env_cc else default["concurrency"]
    )
    return max(0, resolved_rpm), max(0, resolved_cc)


def _disabled() -> bool:
    return os.environ.get("LLM_RATELIMIT_DISABLE") == "1" or not _HAVE_FCNTL


@contextlib.contextmanager
def _locked(path: Path):
    with path.open("a+") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            fh.seek(0)
            raw = fh.read().strip()
            try:
                state = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                state = {}
            state.setdefault("window", [])
            state.setdefault("active", [])
            yield state
            fh.seek(0)
            fh.truncate()
            fh.write(json.dumps(state))
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _purge(state: dict, now: float) -> None:
    state["window"] = [t for t in state["window"] if now - t < _WINDOW_S]
    state["active"] = [
        slot
        for slot in state["active"]
        if now - slot[1] < _SLOT_TTL_S and _pid_alive(int(slot[0]))
    ]


@contextlib.contextmanager
def throttle(account: str, *, rpm: int | None = None, concurrency: int | None = None):
    """
    Контекст-менеджер: держит слот аккаунта на время вызова провайдера.
    Вне POSIX / при LLM_RATELIMIT_DISABLE=1 — прозрачный no-op.
    """
    max_rpm, max_cc = _limits(account, rpm, concurrency)
    if _disabled() or (max_rpm <= 0 and max_cc <= 0):
        yield
        return

    lock_path = _state_dir() / f"{account.lower()}.lock"
    pid = os.getpid()
    deadline = time.monotonic() + _ACQUIRE_TIMEOUT_S
    slot_ts: float | None = None

    while True:
        now = time.time()
        wait = 0.0
        with _locked(lock_path) as state:
            _purge(state, now)
            if max_rpm > 0 and len(state["window"]) >= max_rpm:
                wait = max(_POLL_S, _WINDOW_S - (now - min(state["window"])))
            elif max_cc > 0 and len(state["active"]) >= max_cc:
                wait = _POLL_S
            else:
                slot_ts = now
                state["window"].append(now)
                state["active"].append([pid, now])
        if slot_ts is not None:
            break
        if time.monotonic() >= deadline:
            raise RateLimitTimeout(
                f"аккаунт {account!r}: слот не получен за {_ACQUIRE_TIMEOUT_S:.0f}с "
                f"(rpm<={max_rpm}, concurrency<={max_cc})"
            )
        time.sleep(min(wait, 5.0))

    try:
        yield
    finally:
        with _locked(lock_path) as state:
            state["active"] = [s for s in state["active"] if not (int(s[0]) == pid and s[1] == slot_ts)]
