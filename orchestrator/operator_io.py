"""
orchestrator/operator_io.py — единственное место в кодовой базе, где пайплайн
реально задаёт вопрос оператору (до этого модуля `input()` не вызывался нигде:
недостающие поля niche_config падали как pydantic.ValidationError, [TODO]-маркеры
в тексте никто не проверял программно, а human_review/queue.py заполнялся, но
никогда не опустошался и не показывался человеку).

InteractiveOperatorPrompt — реальный input() в терминале. NonInteractiveOperatorPrompt
— для CI/смоук-тестов: не блокирует выполнение, а сразу бросает OperatorInputRequired,
чтобы вызывающий код (scripts/run_pipeline.py) мог принять решение сам (обычно —
упасть с понятным сообщением, а не зависнуть в ожидании stdin).
"""

from __future__ import annotations

from typing import Protocol


class OperatorInputRequired(RuntimeError):
    """В --non-interactive режиме: пайплайну нужен ответ оператора, но его негде взять."""


class OperatorPrompt(Protocol):
    def ask(self, question: str, *, default: str | None = None) -> str: ...
    def confirm(self, question: str, *, default: bool = False) -> bool: ...


class InteractiveOperatorPrompt:
    def ask(self, question: str, *, default: str | None = None) -> str:
        suffix = f" [{default}]" if default is not None else ""
        while True:
            answer = input(f"{question}{suffix}: ").strip()
            if answer:
                return answer
            if default is not None:
                return default
            print("Нужен непустой ответ.")

    def confirm(self, question: str, *, default: bool = False) -> bool:
        hint = "Y/n" if default else "y/N"
        answer = input(f"{question} [{hint}]: ").strip().lower()
        if not answer:
            return default
        return answer in ("y", "yes", "д", "да")


class NonInteractiveOperatorPrompt:
    def ask(self, question: str, *, default: str | None = None) -> str:
        if default is not None:
            return default
        raise OperatorInputRequired(question)

    def confirm(self, question: str, *, default: bool = False) -> bool:
        return default
