"""
Тесты agents/preflight.py — без сети/реального `claude -p`: headless_claude
мокается через monkeypatch, чтобы проверить только логику preflight.py самого
по себе (агрегация проблем, коды выхода), не транспорт.

Запуск: cd "AI agent content" && python3 -m pytest tests/test_preflight.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents import headless_claude as headless_claude_mod
from agents import preflight


def test_check_openrouter_present(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    ok, msg = preflight.check_openrouter(required=True)
    assert ok is True
    assert "задан" in msg


def test_check_openrouter_missing_required(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    ok, msg = preflight.check_openrouter(required=True)
    assert ok is False
    assert "OPENROUTER_API_KEY" in msg


def test_check_openrouter_missing_not_required(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    ok, _ = preflight.check_openrouter(required=False)
    assert ok is True


def test_check_claude_cli_binary_not_found(monkeypatch):
    def _raise():
        raise RuntimeError("claude CLI не найден нигде")

    monkeypatch.setattr(headless_claude_mod, "_resolve_claude_binary", _raise)
    ok, msg = preflight.check_claude_cli()
    assert ok is False
    assert "не найден" in msg


def test_check_claude_cli_ping_fails(monkeypatch):
    monkeypatch.setattr(headless_claude_mod, "_resolve_claude_binary", lambda: "/usr/bin/claude")

    def _raise(**kwargs):
        raise headless_claude_mod.HeadlessClaudeError("workspace has not been trusted", model="claude-haiku-4-5-20251001")

    monkeypatch.setattr(headless_claude_mod, "call_structured", _raise)
    ok, msg = preflight.check_claude_cli()
    assert ok is False
    assert "не отвечает" in msg


def test_check_claude_cli_ping_succeeds(monkeypatch):
    monkeypatch.setattr(headless_claude_mod, "_resolve_claude_binary", lambda: "/usr/bin/claude")
    monkeypatch.setattr(
        headless_claude_mod, "call_structured", lambda **kwargs: preflight._PingResult(ok=True)
    )
    ok, msg = preflight.check_claude_cli()
    assert ok is True
    assert "отвечает" in msg


def test_check_xmlriver_missing_keys_required(monkeypatch):
    monkeypatch.delenv("XMLRIVER_USER_ID", raising=False)
    monkeypatch.delenv("XMLRIVER_API_KEY", raising=False)
    ok, msg = preflight.check_xmlriver(required=True)
    assert ok is False
    assert "XMLRIVER" in msg


def test_check_xmlriver_missing_keys_not_required(monkeypatch):
    monkeypatch.delenv("XMLRIVER_USER_ID", raising=False)
    monkeypatch.delenv("XMLRIVER_API_KEY", raising=False)
    ok, _ = preflight.check_xmlriver(required=False)
    assert ok is True


def test_check_xmlriver_ping_fails(monkeypatch):
    monkeypatch.setenv("XMLRIVER_USER_ID", "u")
    monkeypatch.setenv("XMLRIVER_API_KEY", "k")
    from integrations import serp_client as serp_client_mod

    def _raise(*args, **kwargs):
        raise RuntimeError("xmlriver code=500")

    monkeypatch.setattr(serp_client_mod, "fetch_google_serp", _raise)
    ok, msg = preflight.check_xmlriver(required=True)
    assert ok is False
    assert "не отвечает" in msg


def test_check_xmlriver_ping_succeeds(monkeypatch):
    monkeypatch.setenv("XMLRIVER_USER_ID", "u")
    monkeypatch.setenv("XMLRIVER_API_KEY", "k")
    from integrations import serp_client as serp_client_mod

    monkeypatch.setattr(serp_client_mod, "fetch_google_serp", lambda *a, **k: object())
    ok, msg = preflight.check_xmlriver(required=True)
    assert ok is True
    assert "отвечает" in msg


def test_run_preflight_aggregates_all_problems(monkeypatch):
    monkeypatch.setattr(preflight, "check_claude_cli", lambda: (False, "cli broken"))
    monkeypatch.setattr(preflight, "check_openrouter", lambda required: (False, "no key"))
    monkeypatch.setattr(preflight, "check_xmlriver", lambda required: (False, "no xmlriver"))
    problems = preflight.run_preflight()
    assert problems == ["cli broken", "no key", "no xmlriver"]


def test_run_preflight_empty_when_all_ok(monkeypatch):
    monkeypatch.setattr(preflight, "check_claude_cli", lambda: (True, "ok"))
    monkeypatch.setattr(preflight, "check_openrouter", lambda required: (True, "ok"))
    monkeypatch.setattr(preflight, "check_xmlriver", lambda required: (True, "ok"))
    assert preflight.run_preflight() == []


def test_preflight_or_exit_raises_systemexit_on_problems(monkeypatch):
    monkeypatch.setattr(preflight, "check_claude_cli", lambda: (False, "cli broken"))
    monkeypatch.setattr(preflight, "check_openrouter", lambda required: (True, "ok"))
    monkeypatch.setattr(preflight, "check_xmlriver", lambda required: (True, "ok"))
    with pytest.raises(SystemExit) as exc_info:
        preflight.preflight_or_exit()
    assert exc_info.value.code == 1


def test_preflight_or_exit_noop_when_all_ok(monkeypatch):
    monkeypatch.setattr(preflight, "check_claude_cli", lambda: (True, "ok"))
    monkeypatch.setattr(preflight, "check_openrouter", lambda required: (True, "ok"))
    monkeypatch.setattr(preflight, "check_xmlriver", lambda required: (True, "ok"))
    preflight.preflight_or_exit()  # не должно бросать
