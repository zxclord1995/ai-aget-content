"""
Юнит-тесты fact_library/ingest.py. Покрыт конкретный найденный баг: страницы,
где каждый пользовательский отзыв обёрнут в свой <article> (типично для
обзорных сайтов вроде legalbet.ru), отдавали в пайплайн текст первого отзыва
вместо настоящей статьи в <main> (см. _html_to_text в ingest.py).
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from fact_library import ingest


_HTML_WITH_REVIEW_ARTICLES_AND_MAIN = """
<html><head><title>Обзор БК Тест</title></head>
<body>
<nav>Меню Меню Меню</nav>
<article class="review">Иванов 1 января Отличная контора, всем советую играть тут долго и счастливо.</article>
<article class="review">Петров 2 января Норм контора, но саппорт долго отвечает на вопросы клиентов.</article>
<main>
<h1>Букмекерская контора Тест</h1>
<p>Лицензия: есть. Минимальный депозит: 100 рублей. Маржа: 4.9%.</p>
<p>Приложение доступно для iOS и Android, поддерживает кэшаут и СБП.</p>
</main>
<footer>Копирайт Копирайт Копирайт</footer>
</body></html>
"""


def test_html_to_text_prefers_main_over_short_review_articles(tmp_path):
    path = tmp_path / "page.html"
    path.write_text(_HTML_WITH_REVIEW_ARTICLES_AND_MAIN, encoding="utf-8")
    doc = ingest.clean_document(path)
    assert "Лицензия" in doc.text
    assert "Минимальный депозит" in doc.text or "депозит" in doc.text
    assert "Иванов" not in doc.text  # текст отзыва не должен был выиграть


def test_html_to_text_falls_back_to_single_article_without_main(tmp_path):
    html = "<html><body><article><h1>Заголовок</h1><p>Лицензия: есть. Маржа: 5%.</p></article></body></html>"
    path = tmp_path / "page.html"
    path.write_text(html, encoding="utf-8")
    doc = ingest.clean_document(path)
    assert "Лицензия" in doc.text
