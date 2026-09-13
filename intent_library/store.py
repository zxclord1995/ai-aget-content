"""
store.py — расположение и чтение каталога интентов. Канон — library/<vertical>/
intents.json (ведётся вручную человеком), формат JSON задан явно (ТЗ, не как у
fact_library/taxonomy.yaml). Только чтение: этот Stage не пишет в библиотеку
(нет "новых предложений интентов" в этом ТЗ — в отличие от fact_library, здесь
не описан подобный merge-workflow).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from schemas import intent_library as IL

LIBRARY_ROOT = Path(__file__).resolve().parent.parent / "library"


def vertical_dir(vertical: str) -> Path:
    return LIBRARY_ROOT / vertical


def intents_path(vertical: str) -> Path:
    return vertical_dir(vertical) / "intents.json"


def load_intents(vertical: str) -> list["IL.IntentDefinition"]:
    p = intents_path(vertical)
    if not p.exists():
        return []
    data = json.loads(p.read_text(encoding="utf-8"))
    return [IL.IntentDefinition.model_validate(row) for row in data.get("intents", [])]
