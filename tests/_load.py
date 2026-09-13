"""
Тонкая обёртка над schemas/__init__.py для обратной совместимости с существующими
тестами (`from _load import block_a, ...`). Вся логика загрузки dotted-модулей теперь
в schemas/__init__.py — переиспользуется и оркестратором.
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from schemas import block_a, block_b, block_c, block_d, block_e, common  # noqa: E402,F401
