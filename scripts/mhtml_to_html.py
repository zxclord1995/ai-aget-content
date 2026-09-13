"""
Извлекает text/html часть из .mhtml (MIME multipart) и сохраняет как обычный .html
— для скармливания bigram_analysis.py, который читает только .html.

Запуск: cd "AI agent content" && python3 scripts/mhtml_to_html.py
"""

from __future__ import annotations

import email
import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_OUT_DIR = _ROOT / "bigram_analysis" / "pages" / "betboom_promokod" / "competitors"

_FILES = {
    "legalbet_rbmax": "Промокод Бет Бум на сегодня RBMAX - 5 фрибетов 10 000 ₽ для новых игроков.mhtml",
    "vyberusport": "Промокоды BetBoom на сегодня (Июль 2026)_ получить бонусы и фрибеты без депозита _ Выберу Спорт.mhtml",
    "unnamed_july2026": "Промокод БетБум Июль 2026 — фрибет до 10000 ₽ при регистрации в БК BetBoom.mhtml",
    "unnamed_kak_poluchit": "≡ Промокод БетБум на сегодня ИЮЛЬ 2026 – как получить, где вводить при регистрации.mhtml",
}


def extract_html(mhtml_path: Path) -> str:
    raw = mhtml_path.read_bytes()
    msg = email.message_from_bytes(raw)
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                payload = part.get_payload(decode=True)
                charset = part.get_content_charset() or "utf-8"
                return payload.decode(charset, errors="replace")
        raise RuntimeError(f"text/html часть не найдена в {mhtml_path.name}")
    else:
        payload = msg.get_payload(decode=True)
        charset = msg.get_content_charset() or "utf-8"
        return payload.decode(charset, errors="replace")


def main() -> None:
    _OUT_DIR.mkdir(parents=True, exist_ok=True)
    for label, filename in _FILES.items():
        src = _ROOT / filename
        if not src.exists():
            print(f"ПРОПУСК (не найден): {filename}")
            continue
        content = extract_html(src)
        out_path = _OUT_DIR / f"{label}.html"
        out_path.write_text(content, encoding="utf-8")
        print(f"{label}: {len(content)} символов -> {out_path}")


if __name__ == "__main__":
    main()
