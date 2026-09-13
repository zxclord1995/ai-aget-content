"""
schemas/ — Pydantic-контракты артефактов block_a.json..block_e.json (Этап 1 ТЗ).

Файлы называются с точкой в имени (block_a.schema.py и т.д.) по структуре ТЗ раздел 4,
поэтому их нельзя импортировать обычным `import block_a.schema`. Этот __init__.py
загружает их через importlib один раз и переэкспортирует под чистыми именами:

    from schemas import block_a, block_b, block_c, block_d, block_e, common
    artifact = block_a.BlockAArtifact(...)

common.py импортируется как обычный модуль (в имени нет точки); block_*.schema.py
внутри себя делают `from common import ...`, поэтому каталог schemas/ должен быть
на sys.path — это обеспечивается ниже, один раз, при первом импорте пакета.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_DIR = Path(__file__).resolve().parent

if str(_DIR) not in sys.path:
    sys.path.insert(0, str(_DIR))


def _load_dotted_module(filename: str):
    module_name = filename.replace(".", "_")
    spec = importlib.util.spec_from_file_location(module_name, _DIR / filename)
    if spec is None or spec.loader is None:
        raise ImportError(f"Не удалось создать spec для {filename}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


import common  # noqa: E402  обычный импорт, в имени файла нет точки

block_a = _load_dotted_module("block_a.schema.py")
block_b = _load_dotted_module("block_b.schema.py")
block_c = _load_dotted_module("block_c.schema.py")
block_d = _load_dotted_module("block_d.schema.py")
block_e = _load_dotted_module("block_e.schema.py")
fact_library = _load_dotted_module("fact_library.schema.py")
intent_library = _load_dotted_module("intent_library.schema.py")

__all__ = ["common", "block_a", "block_b", "block_c", "block_d", "block_e", "fact_library", "intent_library"]
