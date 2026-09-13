"""
Контракт-тесты на rules/*.md — сами файлы правил никогда не тестировались,
только код, который их читает. Два инварианта:

1. Потолок размера. rules/X_rules.md уходит ЦЕЛИКОМ в system_prompt каждого
   headless-вызова соответствующего *_agent.py (см. load_rules_slice() в каждом
   из них) — раздувшийся файл правил тихо увеличивает стоимость и латентность
   каждого вызова, и никто это не заметит без явной проверки размера.

2. Согласованность номеров правил между агентом и ЕГО СОБСТВЕННЫМ rules-файлом.
   Каждый *_agent.py, у которого есть _RULES_PATH, привязан к ровно одному
   rules/X_rules.md — это единственный текст, который видит модель (ТЗ 5:
   "релевантный срез /rules/*.md, не весь мастер-промпт"). Если докстринг/
   user_content агента ссылается на "правило 1.4f", а в его rules-файле такого
   раздела нет — это не опечатка ревьюера, а реальный разрыв: заявленное
   обоснование решения модели физически отсутствует в тексте, который эта
   модель получает.

   Проверка НАМЕРЕННО ограничена парой (agent_file, его собственный rules_file)
   — не всем кодом против всего rules/ разом. Много номеров правил в коде
   (agents/orchestrator/schemas) описывают чисто-кодовую логику (ТЗ 2.5:
   countable — код, не LLM) и осознанно не входят ни в один rules-срез
   (напр. 1.4b "чужие промокоды DO_NOT_MENTION" — работа catalog-кода, не
   промпта). Сверять эти номера с rules/*.md значило бы требовать от LLM-среза
   содержать правила, которые ей в принципе не нужны.

Не проверяет содержательную полноту правил (семантика, не countable) — только
структурные инварианты: непустой файл, потолок размера, номер сослался -> номер
существует в тексте, который реально видит модель.

Запуск: cd "AI agent content" && python3 -m pytest tests/test_rules_docs_contract.py -v
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

_RULES_DIR = _ROOT / "rules"
_AGENTS_DIR = _ROOT / "agents"

# Только "точные" ссылки на конкретный подпункт (буква после номера) — общая
# ссылка на семью правил без буквы ("правила 1.4") намеренно не проверяется:
# это категориальная, не точечная ссылка на текст документа.
_RULE_CITATION_RE = re.compile(r"правил[ауоеы]?\s+(\d+\.\d+[a-z])\b", re.IGNORECASE)
_RULES_PATH_DEF_RE = re.compile(r'_RULES_PATH\s*=.*"rules"\s*/\s*"([^"]+)"')

_MAX_RULES_FILE_CHARS = 20_000  # ~5k токенов system_prompt/вызов — потолок замечен вручную, не из ТЗ


def _rules_files() -> list[Path]:
    files = sorted(_RULES_DIR.glob("*.md"))
    assert files, f"Нет ни одного файла правил в {_RULES_DIR}"
    return files


def _agent_rules_pairs() -> list[tuple[Path, Path]]:
    """(agent.py, его rules/X_rules.md) для каждого файла с _RULES_PATH."""
    pairs = []
    for path in _AGENTS_DIR.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        m = _RULES_PATH_DEF_RE.search(path.read_text(encoding="utf-8"))
        if m:
            pairs.append((path, _RULES_DIR / m.group(1)))
    assert pairs, "Не найдено ни одного агента с _RULES_PATH — проверь _RULES_PATH_DEF_RE"
    return pairs


@pytest.mark.parametrize("path", _rules_files(), ids=lambda p: p.name)
def test_rules_file_not_empty(path: Path) -> None:
    assert path.read_text(encoding="utf-8").strip(), f"{path} пуст"


@pytest.mark.parametrize("path", _rules_files(), ids=lambda p: p.name)
def test_rules_file_within_size_budget(path: Path) -> None:
    size = len(path.read_text(encoding="utf-8"))
    assert size <= _MAX_RULES_FILE_CHARS, (
        f"{path.name}: {size} символов > потолка {_MAX_RULES_FILE_CHARS}. Этот файл "
        "целиком уходит в system_prompt каждого headless-вызова — раздувшийся файл "
        "тихо увеличивает стоимость/латентность каждого вызова агента, который его использует."
    )


@pytest.mark.parametrize("pair", _agent_rules_pairs(), ids=lambda pair: pair[0].name)
def test_agent_rule_citations_exist_in_its_own_rules_file(pair: tuple[Path, Path]) -> None:
    agent_path, rules_path = pair
    assert rules_path.exists(), f"{agent_path.name}: _RULES_PATH указывает на несуществующий {rules_path}"

    agent_text = agent_path.read_text(encoding="utf-8")
    rules_text = rules_path.read_text(encoding="utf-8")

    cited = sorted(set(_RULE_CITATION_RE.findall(agent_text)))
    missing = [num for num in cited if num not in rules_text]
    assert not missing, (
        f"{agent_path.name} ссылается на номера правил {missing}, которых нет в "
        f"{rules_path.name} — это единственный текст правил, который получает модель "
        f"в этом агенте (ТЗ 5). Либо добавить раздел в {rules_path.name}, либо "
        "исправить/убрать ссылку на номер в коде."
    )
