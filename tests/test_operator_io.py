"""
Тесты orchestrator/operator_io.py — единственное место, где пайплайн реально
задаёт вопрос оператору (до этого модуля input() не вызывался нигде в кодовой базе).

Запуск: cd "AI agent content" && python3 -m pytest tests/test_operator_io.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from orchestrator.operator_io import (
    InteractiveOperatorPrompt,
    NonInteractiveOperatorPrompt,
    OperatorInputRequired,
)


def test_non_interactive_ask_without_default_raises_immediately():
    prompt = NonInteractiveOperatorPrompt()
    with pytest.raises(OperatorInputRequired):
        prompt.ask("Заполните niche.vertical")


def test_non_interactive_ask_with_default_does_not_raise():
    prompt = NonInteractiveOperatorPrompt()
    assert prompt.ask("Заполните niche.vertical", default="беттинг") == "беттинг"


def test_non_interactive_confirm_returns_default_without_blocking():
    prompt = NonInteractiveOperatorPrompt()
    assert prompt.confirm("Опубликовать несмотря на TODO?", default=False) is False
    assert prompt.confirm("Опубликовать несмотря на TODO?", default=True) is True


def test_interactive_ask_reads_stdin(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _prompt="": "беттинг")
    prompt = InteractiveOperatorPrompt()
    assert prompt.ask("Заполните niche.vertical") == "беттинг"


def test_interactive_ask_reprompts_on_empty_answer_without_default(monkeypatch):
    answers = iter(["", "  ", "беттинг"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))
    prompt = InteractiveOperatorPrompt()
    assert prompt.ask("Заполните niche.vertical") == "беттинг"


def test_interactive_confirm_accepts_ru_and_en_yes(monkeypatch):
    prompt = InteractiveOperatorPrompt()
    for yes in ("y", "yes", "д", "да", "Y", "ДА"):
        monkeypatch.setattr("builtins.input", lambda _prompt="", _yes=yes: _yes)
        assert prompt.confirm("Продолжить?") is True


def test_interactive_confirm_empty_answer_uses_default(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _prompt="": "")
    prompt = InteractiveOperatorPrompt()
    assert prompt.confirm("Продолжить?", default=True) is True
    assert prompt.confirm("Продолжить?", default=False) is False
