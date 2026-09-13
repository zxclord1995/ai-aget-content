"""
Собирает projects/bk_betboom_promokod_v4/block_c.json в чистый standalone HTML
для прогона через bigram_analysis/bigram_analysis.py (наша страница vs конкуренты).

Запуск: cd "AI agent content" && python3 scripts/build_v4_html.py
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

import markdown as md

_ROOT = Path(__file__).resolve().parent.parent
_BLOCK_C = _ROOT / "projects" / "bk_betboom_promokod_v4" / "block_c.json"
_OUT = _ROOT / "bigram_analysis" / "pages" / "betboom_promokod" / "our" / "betboom_v4.html"


def _md_to_html(text: str) -> str:
    return md.markdown(text, extensions=["tables"])


def build() -> str:
    data = json.loads(_BLOCK_C.read_text(encoding="utf-8"))

    parts = [
        "<!doctype html><html lang='ru'><head><meta charset='utf-8'>",
        f"<title>{html.escape(data['title'])}</title>",
        f"<meta name='description' content='{html.escape(data['meta_description'])}'>",
        "</head><body>",
        f"<h1>{html.escape(data['h1'])}</h1>",
        f"<p class='lead'>{html.escape(data['lead']['text'])}</p>",
    ]

    for p in data["passages"]:
        parts.append(f"<h2>{html.escape(p['h2_ref'])}</h2>")
        parts.append(_md_to_html(p["text"]))

    for b in data["baseline_sections"]:
        parts.append(f"<h2>{html.escape(b['section_type'])}</h2>")
        parts.append(_md_to_html(b["text"]))

    parts.append("<h2>FAQ</h2>")
    for q in data["faq"]["questions"]:
        parts.append(f"<h3>{html.escape(q['question'])}</h3>")
        parts.append(_md_to_html(q["answer"]))

    parts.append("</body></html>")
    return "\n".join(parts)


if __name__ == "__main__":
    _OUT.parent.mkdir(parents=True, exist_ok=True)
    _OUT.write_text(build(), encoding="utf-8")
    print(f"Сохранено: {_OUT}")
