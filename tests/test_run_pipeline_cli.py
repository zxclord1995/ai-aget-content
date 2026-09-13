"""
Тесты scripts/run_pipeline.py — helper-функции, отвечающие за "всегда спросить
оператора, если есть что спросить" (требование, из-за которого недостающие поля
niche_config раньше падали как pydantic.ValidationError, а не превращались в вопрос).

Запуск: cd "AI agent content" && python3 -m pytest tests/test_run_pipeline_cli.py -v
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from orchestrator.operator_io import NonInteractiveOperatorPrompt, OperatorInputRequired
from scripts.run_pipeline import _check_todo_markers, load_niche_config
from tests.test_todo_gate import _minimal_block_c


_COMPLETE_CONFIG = {
    "entity_frame": {
        "main_entity": "промокод бетбум", "entity_type": "продукт",
        "trigger": "поиск промокода перед регистрацией", "context": "YMYL-ниша беттинга",
    },
    "niche": {"vertical": "беттинг", "is_ymyl": True},
    "target": {"target_query": "промокод бетбум", "url_slug": "/bk/betboom/promokod/"},
    "inputs_available": {
        "gsc_export": True, "serp_highlights": True, "competitors_list": True, "wordstat_export": False,
    },
}


class _ScriptedPrompt:
    """Отвечает по заранее заданному словарю loc-path(строкой) -> ответ; иначе падает по-честному, не угадывает."""

    def __init__(self, answers: dict[str, str]) -> None:
        self._answers = answers
        self.asked: list[str] = []

    def ask(self, question: str, *, default: str | None = None) -> str:
        self.asked.append(question)
        for key, value in self._answers.items():
            if key in question:
                return value
        raise AssertionError(f"Нет заготовленного ответа на вопрос: {question}")

    def confirm(self, question: str, *, default: bool = False) -> bool:
        raise AssertionError("не ожидается в этих тестах")


def test_load_niche_config_complete_file_does_not_ask_anything(tmp_path):
    config_path = tmp_path / "niche_config.json"
    config_path.write_text(json.dumps(_COMPLETE_CONFIG, ensure_ascii=False), encoding="utf-8")
    prompt = _ScriptedPrompt({})

    config = load_niche_config(config_path, prompt, resolved_path=tmp_path / "resolved.json")

    assert config.target.target_query == "промокод бетбум"
    assert prompt.asked == []
    assert (tmp_path / "resolved.json").exists()


def test_load_niche_config_asks_for_missing_field_and_retries(tmp_path):
    incomplete = json.loads(json.dumps(_COMPLETE_CONFIG))
    del incomplete["niche"]["vertical"]
    config_path = tmp_path / "niche_config.json"
    config_path.write_text(json.dumps(incomplete, ensure_ascii=False), encoding="utf-8")

    prompt = _ScriptedPrompt({"niche.vertical": "беттинг"})
    config = load_niche_config(config_path, prompt, resolved_path=tmp_path / "resolved.json")

    assert config.niche.vertical == "беттинг"
    assert any("niche.vertical" in q for q in prompt.asked)
    resolved = json.loads((tmp_path / "resolved.json").read_text(encoding="utf-8"))
    assert resolved["niche"]["vertical"] == "беттинг"  # патч сохранён на будущее


def test_load_niche_config_non_interactive_raises_instead_of_hanging(tmp_path):
    incomplete = json.loads(json.dumps(_COMPLETE_CONFIG))
    del incomplete["target"]["target_query"]
    config_path = tmp_path / "niche_config.json"
    config_path.write_text(json.dumps(incomplete, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(OperatorInputRequired):
        load_niche_config(config_path, NonInteractiveOperatorPrompt(), resolved_path=tmp_path / "resolved.json")


def test_check_todo_markers_clean_content_passes_silently():
    block_c = _minimal_block_c(lead_text="Чисто.", passage_text="Чисто.", faq_answer="Чисто.", baseline_text="Чисто.")
    assert _check_todo_markers(block_c, NonInteractiveOperatorPrompt(), non_interactive=True, allow=False) is True


def test_check_todo_markers_non_interactive_blocks_without_allow_flag():
    block_c = _minimal_block_c(
        lead_text="[TODO: нужен реальный источник]", passage_text="Чисто.", faq_answer="Чисто.", baseline_text="Чисто.",
    )
    assert _check_todo_markers(block_c, NonInteractiveOperatorPrompt(), non_interactive=True, allow=False) is False


def test_check_todo_markers_allow_flag_overrides_block():
    block_c = _minimal_block_c(
        lead_text="[TODO: нужен реальный источник]", passage_text="Чисто.", faq_answer="Чисто.", baseline_text="Чисто.",
    )
    assert _check_todo_markers(block_c, NonInteractiveOperatorPrompt(), non_interactive=True, allow=True) is True
