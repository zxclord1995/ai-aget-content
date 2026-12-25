"""
integrations/serp_client.py — живой SERP-коллектор Google через xmlriver
(xmlriver.com/search_google/xml). Только Google, Яндекс сознательно не нужен
(решение пользователя). Заменяет источник данных для agents/block_a/collector_serp.py:
на выходе те же SerpSnippetRow, что даёт parse_serp_bold_export() из bbbold.xlsx —
downstream-код (top_competitor_domains/bold_text_corpus/classify_fs_format/
featured_snippet_rows) не меняется вообще, меняется только откуда берутся строки.

Прогнано вживую 2026-08-17 на реальном XMLRIVER_USER_ID/XMLRIVER_API_KEY:
- loc=2643 подтверждён эмпирически как Россия (русскоязычный PAA + .ru-домены
  в выдаче по нишевым запросам беттинг-тематики, напр. "промокод betboom").
- <hlword>...</hlword> внутри CDATA <passage> — подсветка термина; регуляркой
  вырезаются только сами подсвеченные фразы в text_bold — та же семантика,
  что колонка text_bolds в bbbold.xlsx (вырезанные фрагменты, не полный
  сниппет), чтобы не менять поведение существующих потребителей text_bold
  (catalog_builder.extract_promo_codes, pfs_builder, predicate_extractor).
  ПОЛНЫЙ текст того же <passage> (без обрезки до bold-слов) отдельно кладётся
  в text_full — сам <passage> уже содержит связный текст сниппета Google, а
  не только подсветку; см. schemas.SerpSnippetRow.text_full и
  agents/block_a/collector_serp.py:full_text_corpus.
- <addresults><relatedQuestions> — PAA прямо в том же ответе, бесплатно.

СВЕРЕНО с официальной документацией xmlriver.com/apidoc/ (2026-09-13,
api-about/api-rq/api-answerbox — см. сессию этой правки):
- Параметр `additional` (список через запятую) — единственный надёжный способ
  гарантировать блоки независимо от галочек в личном кабинете (GET-параметры
  приоритетнее настроек аккаунта, "api-about"). Здесь запрашиваются:
  `rq` (Related Questions/PAA), `google_first_position` (Featured Snippet,
  тег <zeroposition>), `es` (Extended Snippet). Без явного запроса эти блоки
  зависят от состояния аккаунта и могут отсутствовать даже при живом трафике.
- <zeroposition> — отдельный блок верхнего уровня (не внутри <group>/<doc>):
  <title>/<type>/<url>/<snippet> (+<snippettable> для табличных ответов,
  +<lyrics> для песен). type="organic_result" — классический Featured
  Snippet; type="song" — блок текста песни (отбрасываем для is_featured).
  Сопоставляется с organic-строкой по url: если url входит в rows — на этой
  строке is_featured=True; иначе честно попадает в featured_snippet_* поля
  GoogleSerpResult без привязки к конкретной строке (Google иногда показывает
  нулевую позицию для страницы вне обычного топ-10 этого конкретного запроса).
- Отдельный режим `setab=rq&count=N` (до 50) даёт ТОЛЬКО PAA одним запросом с
  заполненными title/snippet/url на каждый вопрос — здесь не используется:
  `additional=rq` бесплатно идёт тем же запросом, что и органика, ценой более
  скудных title/snippet/url (см. api-rq: без setab=rq они пустые без платной
  галочки "Related Questions с ответами"); нам для PAA как источника интентов
  достаточно текста вопроса, question всегда заполнен в обоих режимах.

AI Overview (текст, не только флаг): по документации xmlriver.com/apidoc/api-ai/
контент отдаётся в теге <answer> как HTML, закодированный в base64, и появляется
в ответе, ТОЛЬКО если в личном кабинете (xmlriver.com/queries/) включена платная
галочка "Обзор от ИИ" — это настройка аккаунта, не параметр URL, добавить её
кодом нельзя. Без неё доступен только <ai><present>0|1</present></ai> — флаг,
показывает ли Google вообще AI Overview по этому запросу, без содержимого.
ЧЕСТНАЯ ОГОВОРКА: путь декодирования <answer> не проверен вживую (галочка не
была включена в этой сессии) — перед реальным использованием прогнать один
запрос с включённой галочкой и сверить путь тега/структуру HTML внутри base64.

Featured snippet: в обоих проверенных вживую запросах contenttype каждого doc
был "organic" — явного маркера классического featured snippet в ответе не
нашлось (похоже, Google сейчас чаще показывает AI Overview вместо classic FS
для многих запросов на этом аккаунте). is_featured всегда False на выходе
отсюда — честно, не выдумывается. Формат самого верхнего сниппета всё равно
можно оценить эвристикой classify_fs_format() из collector_serp.py поверх
text_bold, если понадобится.
"""

from __future__ import annotations

import base64
import os
import re
import sys
import dataclasses
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import urlparse
from xml.etree import ElementTree

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agents.block_a.collector_serp import SerpSnippetRow, classify_source_class

_ENDPOINT = "http://xmlriver.com/search_google/xml"
_HLWORD_RE = re.compile(r"<hlword>(.*?)</hlword>", re.DOTALL)

DEFAULT_LOC_RUSSIA = 2643  # Google Ads geotarget criteria id, подтверждено вживую по PAA/доменам


class XmlriverError(RuntimeError):
    """xmlriver вернул <error code=...> вместо результатов."""


@dataclass(frozen=True)
class GoogleSerpResult:
    rows: list[SerpSnippetRow]
    related_questions: list[str]  # PAA, addresults/relatedQuestions
    ai_overview_present: bool
    ai_overview_html: str | None  # None, если платная галочка "Обзор от ИИ" не включена в кабинете
    featured_snippet_url: str | None = None  # <zeroposition><url> — None, если блока не было в ответе
    featured_snippet_type: str | None = None  # "organic_result" | "song" | ...
    featured_snippet_text: str | None = None  # <zeroposition><snippet> — полный текст, не bold-фрагмент


_TAG_RE = re.compile(r"<[^>]+>")


def _extract_bold(text: str | None) -> str | None:
    if not text:
        return None
    matches = _HLWORD_RE.findall(text)
    return " ".join(m.strip() for m in matches if m.strip()) or None


def _extract_full_text(text: str | None) -> str | None:
    """Тот же <passage>, но без обрезки до bold-слов — просто снятые <hlword>-теги."""
    if not text:
        return None
    stripped = _HLWORD_RE.sub(lambda m: m.group(1), text)
    stripped = _TAG_RE.sub("", stripped).strip()
    return stripped or None


_RETRYABLE_ERROR_CODES = {"500"}  # "Выполните перезапрос" — упрямый апстрим Google, не наша ошибка


def fetch_google_serp(
    query: str,
    *,
    user_id: str | None = None,
    api_key: str | None = None,
    loc: int = DEFAULT_LOC_RUSSIA,
    groupby: int = 10,
    timeout_s: float = 30.0,
    retries: int = 2,
) -> GoogleSerpResult:
    uid = user_id or os.environ.get("XMLRIVER_USER_ID")
    key = api_key or os.environ.get("XMLRIVER_API_KEY")
    if not uid or not key:
        raise RuntimeError("XMLRIVER_USER_ID/XMLRIVER_API_KEY не найдены ни в аргументах, ни в окружении")

    root: ElementTree.Element | None = None
    last_error: XmlriverError | None = None
    for _ in range(retries + 1):
        response = requests.get(
            _ENDPOINT,
            params={
                "user": uid, "key": key, "query": query, "loc": loc, "groupby": groupby,
                # rq=PAA, google_first_position=Featured Snippet (<zeroposition>), es=Extended
                # Snippet — GET-параметр приоритетнее галочек в личном кабинете (api-about).
                "additional": "rq,google_first_position,es",
                # highlights=1 (2026-09-29, реальный кейс — a9/a10 пустые на прогоне Балтбета):
                # ОТДЕЛЬНЫЙ параметр верхнего уровня, НЕ значение внутри additional= — без
                # него xmlriver не оборачивает title/snippet в CDATA с <hlword>, весь text_bold/
                # title_bold ниже молча остаётся None. Подтверждено вживую и документацией
                # xmlriver.com/apidoc/api-about/ ("При передаче highlights=1 тайтл и сниппет
                # заключаются в <![CDATA[...]]> и содержат тег <hlword>"). Раньше отсутствие
                # этого параметра не роняло прогон (a9_predicate_map/a10_bold_families
                # молча оставались available=True с пустыми списками — не ошибка, а тихий
                # недобор данных), только через content_bold-производные артефакты.
                "highlights": 1,
            },
            timeout=timeout_s,
        )
        response.raise_for_status()
        candidate = ElementTree.fromstring(response.content)
        error = candidate.find("./response/error")
        if error is None:
            root = candidate
            break
        last_error = XmlriverError(f"xmlriver code={error.get('code')}: {error.text}")
        if error.get("code") not in _RETRYABLE_ERROR_CODES:
            raise last_error
    if root is None:
        assert last_error is not None
        raise last_error

    rows: list[SerpSnippetRow] = []
    for idx, group in enumerate(root.findall("./response/results/grouping/group"), start=1):
        doc = group.find("doc")
        if doc is None:
            continue
        url = (doc.findtext("url") or "").strip()
        if not url:
            continue
        try:
            position = int(group.get("id", idx))
        except ValueError:
            position = idx
        domain = urlparse(url).netloc.removeprefix("www.")
        passage_raw = doc.findtext("passages/passage")
        rows.append(
            SerpSnippetRow(
                query=query,
                position=position,
                url=url,
                domain=domain,
                base_domain=domain,
                title_bold=_extract_bold(doc.findtext("title")),
                text_bold=_extract_bold(passage_raw),
                is_featured=False,  # переопределяется ниже, если url совпал с <zeroposition>
                text_full=_extract_full_text(passage_raw),
            )
        )

    related_questions = [
        q for item in root.findall("./response/addresults/relatedQuestions/item")
        if (q := (item.findtext("question") or "").strip())
    ]

    ai_node = root.find("./response/ai")
    ai_present = bool(ai_node is not None and (ai_node.findtext("present") or "0") == "1")
    answer_b64 = (root.findtext("./response/ai/answer") or root.findtext("./response/answer") or "").strip()
    ai_overview_html: str | None = None
    if answer_b64:
        try:
            ai_overview_html = base64.b64decode(answer_b64).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            ai_overview_html = None

    # <zeroposition> — Featured Snippet, блок верхнего уровня (не внутри group/doc),
    # требует additional=google_first_position. type="organic_result" — классический
    # FS с текстом/таблицей; type="song" — лирика, не размечаем как is_featured (см.
    # докстринг модуля). Сопоставляем с уже собранными rows по url: если страница из
    # zeroposition входит в органику — помечаем её is_featured=True вместо гадания.
    zp = root.find("./response/zeroposition")
    featured_snippet_url = featured_snippet_type = featured_snippet_text = None
    if zp is not None:
        zp_type = (zp.findtext("type") or "").strip() or None
        zp_url = (zp.findtext("url") or "").strip() or None
        zp_snippet = (zp.findtext("snippet") or "").strip() or None
        if zp_type == "organic_result":
            featured_snippet_url, featured_snippet_type, featured_snippet_text = zp_url, zp_type, zp_snippet
            if zp_url:
                rows = [(dataclasses.replace(r, is_featured=True) if r.url == zp_url else r) for r in rows]

    # Харвест-паспорт (П1, 1.5 плана внедрения legalbet-skill) — до этой правки
    # source_class/harvested_at оставались на дефолтах ("unknown"/None) на живом
    # пути несмотря на докстринг SerpSnippetRow, утверждающий обратное (см. его
    # docstring: "Заполняется по-настоящему только в live_serp_collector.py").
    # Считаем ПОСЛЕ zeroposition-патча is_featured, не при первом конструировании
    # rows выше — иначе строка, которая позже помечается featured, классифицировалась
    # бы по устаревшему is_featured=False и получила бы "body"/"meta" вместо "lead".
    # harvested_at — реальная дата этого HTTP-запроса (не выдумка, в отличие от
    # офлайн-парсера bbbold.xlsx, где дата съёма неизвестна и намеренно None).
    today = date.today()
    rows = [
        dataclasses.replace(
            r,
            source_class=classify_source_class(
                title_bold=r.title_bold, text_bold=r.text_bold, is_featured=r.is_featured,
            ),
            harvested_at=today,
        )
        for r in rows
    ]

    return GoogleSerpResult(
        rows=rows,
        related_questions=related_questions,
        ai_overview_present=ai_present,
        ai_overview_html=ai_overview_html,
        featured_snippet_url=featured_snippet_url,
        featured_snippet_type=featured_snippet_type,
        featured_snippet_text=featured_snippet_text,
    )
