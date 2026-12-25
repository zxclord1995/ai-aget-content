"""
Юнит-тест agents/block_c/passage_writer_agent.py::load_rules_slice() — срез
rules/block_c_rules.md под роль writer'а (2026-09-29, по прямому запросу
оператора: не все секции общего файла применимы к изолированному писателю
одного пассажа, см. докстринг _filter_rules_for_passage_writer).
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from agents.block_c import passage_writer_agent as W


def _minimal_user_content(**overrides):
    base = dict(
        heading="Что такое промокод БК Пример", formula=None, gsc_axis_name=None,
        gsc_axis_keywords=[], vertex_hints=[], key_facts=[], is_top3_by_impr=False,
    )
    base.update(overrides)
    return W.build_passage_user_content(**base)


def test_build_passage_user_content_renders_key_theses_and_constraints():
    # 2026-09-30, по прямому запросу оператора: content_brief один не давал писателю
    # ни конкретных обязательных утверждений, ни явных границ с соседними H2.
    content = _minimal_user_content(
        key_theses=["код не создаёт бонус сам по себе", "форматов бонусов в нише шесть"],
        constraints=["не суммы фрибета — это в другом H2"],
    )
    assert "Тезисы, которые ОБЯЗАНЫ попасть в текст" in content
    assert "код не создаёт бонус сам по себе" in content
    assert "НЕ раскрывай здесь" in content
    assert "не суммы фрибета — это в другом H2" in content


def test_build_passage_user_content_omits_empty_theses_and_constraints():
    content = _minimal_user_content(key_theses=None, constraints=None)
    assert "Тезисы, которые ОБЯЗАНЫ попасть" not in content
    assert "НЕ раскрывай здесь" not in content


def test_citation_phrases_split_latin_gets_parenthetical_instruction():
    # 2026-09-30, по прямому запросу оператора: реальный прогон показал, что общая
    # инструкция ("переформулируй ближайшее предложение под фразу") на фразе
    # смешанного письма ("baltbet промокод") заставила модель придумать отдельное
    # предложение-объяснение вместо органичной вставки — псевдо-факт про транслитерацию.
    content = _minimal_user_content(
        citation_phrases=["промокод балтбет", "балтбет промокод", "baltbet промокод"],
    )
    # кириллические фразы — в общей инструкции с антипаттерном 2.9
    assert "промокод балтбет" in content and "балтбет промокод" in content
    assert "антипаттерн-\nпроверку 2.9" in content or "антипаттерн-проверку 2.9" in content
    # латинская/смешанная фраза — отдельная инструкция про скобки, не общая
    assert "baltbet промокод" in content
    assert "в скобках" in content
    assert "метазачин" in content


def test_citation_phrases_all_cyrillic_has_no_parenthetical_instruction():
    content = _minimal_user_content(citation_phrases=["промокод балтбет", "балтбет промокод"])
    assert "в скобках" not in content and "метазачин" not in content


def test_load_rules_slice_drops_sections_not_relevant_to_writer():
    s = W.load_rules_slice()
    # 2.1 — чужая роль (lead_writer), 2.2b/2.2c — ссылаются на недоступные писателю
    # данные (каталог T1-Tn, сырой impr), 2.7b — не наблюдаемо на уровне 1 вызова,
    # 9.1c — код-side формула (counters.py), "Роли агентов" — документация для
    # человека. "## 2.1 " с пробелом/тире, чтобы не поймать "## 2.10"/"## 2.11" и т.п.
    for excluded in ("## 2.1 ", "## 2.2b", "## 2.2c", "## 2.7b", "## 9.1c", "## Роли агентов"):
        assert excluded not in s, f"{excluded!r} должно быть вырезано из среза writer'а"
    # интро-абзац файла (версия мастер-промпта, имена .py-файлов, "три роли, три
    # промпта") — инженерная документация, не инструкция; заменена коротким
    # заголовком. "Master Prompt" сам по себе не проверяем — фраза легитимно
    # встречается в заголовке ОСТАВЛЕННОЙ секции 2.5/2.5b (отсылка к полному тексту).
    assert "Три роли, три разных system prompt" not in s
    assert "lead_writer_agent.py" not in s and "passage_auditor_agent.py" not in s


def test_load_rules_slice_keeps_sections_relevant_to_writer():
    s = W.load_rules_slice()
    for kept in (
        "## 2.2 ", "## 2.3 ", "## 2.4 ", "## 2.6b", "## 2.6c/2.6d",
        "## 2.8 ", "## 2.8c", "## 2.8d", "## 2.9 ", "## 2.10 ", "## 2.11 ",
        "## 2.12 ", "## 2.13 ", "## 2.14 ", "## 2.15 ", "## 2.16 ", "## 2.17 ",
    ):
        assert kept in s, f"{kept!r} не должно было вырезаться"
    # FAQ-правило (2.5/2.5b) — writer сам пишет и FAQ-ответы, должно остаться
    assert "FAQ" in s and "2.5" in s


def test_load_rules_slice_still_includes_role_and_examples():
    s = W.load_rules_slice()
    assert "# Роль" in s
    assert "Пример 1" in s and "Пример 2" in s


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-v"]))
