"""
Собирает ОДИН читаемый markdown-документ из чекпоинтов block_a.json/block_b.json —
универсальный аутлайн, который может прочитать ЛЮБАЯ модель без доступа к
пайплайну: без кодов F1-F9, без номеров правил (2.9/2.13...), без внутренних
enum'ов — только простой язык. Внутренние коды при этом остаются в самом
пайплайне (rules/*.md, schemas/*.py) — этот файл их не заменяет, а переводит
для внешнего читателя.

Намеренно НЕ включает данные Block D (триплеты): это ретроспективный факт-чек
уже НАПИСАННОГО текста, а не план для письма — аутлайн смотрит только вперёд.

Логика ниже написана как ОБЩИЙ шаблон для любой будущей страницы, не под
конкретную нишу — ничего не хардкожено по имени бренда (см.
_brand_spelling_variants — работает по реальным данным прогона, не по строкам,
зашитым под BetBoom).

GAP-находки (A.11 gap_map) сейчас НЕ используются для построения отдельных
H2-разделов аутлайна. Было опробовано (и убрано): "раздел-преимущество" на
каждый GAP с framing "конкуренты это не покрывают → уникальное преимущество" —
не выдерживает критики, отсутствие темы у конкурентов в топе так же часто
означает "тема никому не интересна", как и "точка дифференциации". Причинная
связь "gap ⇒ ценность" ничем не подтверждена данными A.11 (там есть только
evidence отсутствия темы в SERP, а не evidence реального спроса). Нужен
пересмотр логики (например: поднимать в аутлайн только GAP с независимым
сигналом спроса — привязка к реальному PAA/GSC-запросу, а не сам факт
отсутствия у конкурентов) — до тех пор GAP-данные в рендер не идут.

Чистый код (ТЗ 2.5): ничего не генерирует, только форматирует уже готовые
данные outline_builder_agent.py (content_brief/must_use_facts/faq_outline).

Запуск: cd "AI agent content" && python3 scripts/render_outline_markdown.py
"""

from __future__ import annotations

import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

_CHECKPOINT_DIR = _ROOT / "scripts" / "_betboom_fresh_checkpoints"

_WORD_RE = re.compile(r"[a-zA-Zа-яёА-ЯЁ0-9]+")

# Общие русские служебные/вопросительные слова — не несут смысла для
# сопоставления GAP-находки с заголовком H2 (иначе "какой" в обоих заголовках
# даёт ложное совпадение, не связанное по теме). Независимо от ниши.
_GENERIC_STOPWORDS = {
    "какой", "какая", "какое", "какие", "что", "как", "почему", "когда", "где",
    "который", "которая", "которое", "которые", "этот", "эта", "это", "эти",
    "для", "при", "или", "если", "чтобы", "стоит", "может", "можно", "нужно",
    "есть", "все", "всех", "весь", "также", "только", "просто", "сколько",
}

# Правила тона/стиля (редполитика 2.13-2.17 + 2.2/2.9/2.11) — переведены в
# простые инструкции без номеров: номер правила важен только внутри пайплайна
# (трассировка к источнику), внешней модели он не нужен и не понятен.
_STYLE_GUIDELINES = [
    "Открывай раздел одним плотным предложением: конкретная сущность/бренд + "
    "главный факт + число или условие. 15-70 слов, обычно 25-50.",
    "Один абзац — одна мысль, максимум две. Разные мысли — в разные абзацы или список.",
    "После первого предложения пиши короче и проще. Меняй длину соседних "
    "предложений — не повторяй ритм первого предложения на протяжении всего текста.",
    "Обращайся к читателю на «вы», активный залог. Не «пользователю следует», а «вы можете».",
    "Любую оценку («лучший», «выгодный», «надёжный») подкрепляй фактом рядом. "
    "Не используй эмоциональные штампы и преувеличения.",
    "Не приказывай читателю — кроме двух случаев: срочное предложение с дедлайном "
    "или шаг внутри пронумерованной инструкции.",
    "Не разбивай одну мысль на короткие рубленые фразы ради эффекта — это приём "
    "для художественного текста, не для информационного.",
    "Профессиональный жаргон — только когда он на 100% в тему конкретного раздела.",
]

# Правило 2.6c/2.6d, упрощённое до практической сути (полная формулировка —
# формальная лингвистическая конструкция + SEO-метрика, для универсального
# документа не нужна). Применяется только на YMYL-страницах (условие ниже).
_MYTH_DEBUNKING_GUIDELINE = (
    "Если разбираешь миф или частое заблуждение — объясняй через реальную "
    "механику или исторический контекст. НИКОГДА не через ссылку на статистику "
    "запросов/показов, сторонние каналы (Telegram и т.п.) или конкретный "
    "фейковый код/пример как доказательство."
)

# Формат раздела (было: код формулы F1-F9) — сразу человеческим языком.
_FORMULA_TO_FORMAT = {
    "F1": "Пошаговая инструкция: конкретное действие + бренд/продукт + сумма + условие.",
    "F2": "Конкретный пример: событие/действие → результат с числом.",
    "F3": "Описание: условие + процесс + сроки.",
    "F4": "Список источников или вариантов.",
    "F5": "Причина и следствие: почему так, что делать в этом случае.",
    "F6": "Каталог вариантов с суммами (какой вариант что даёт).",
    "F7": "Таблица.",
    "F8": "Маркированный список (топ/рейтинг вариантов).",
    "F9": "Сравнение нескольких вариантов с явным выводом, какой лучше в какой ситуации.",
}

# Дополнительная инструкция по формату — тоже без номеров правил.
_FORMULA_EXTRA_NOTE = {
    "F7": "Таблица: не больше 5 столбцов и 7 строк (иначе не помещается на экране "
    "телефона). Строки — от самого выгодного варианта к менее выгодному.",
    "F8": "Список: от самого популярного/выгодного пункта к менее.",
    "F6": "Если оформляешь как список — тоже от выгодного к менее.",
}

# 5.1f/5.1h — точные требования по размеру таблиц/списков (сам мастер-промпт,
# не сжатая версия rules/block_b_rules.md, где эта детализация была потеряна).
# Используется только для исключения этих ролей из Baseline-списка — сами
# 5.1f/5.1h-разделы сейчас не строятся (убраны по решению пользователя).
_STRUCTURAL_ROLES = {
    "product_comparison", "pros_cons", "support_contacts",
    "decision_when_not", "decision_scenarios",
}

# Baseline-разделы — фиксированный шаблон площадки, с человеческим пояснением цели.
_BASELINE_HEADING_PURPOSE: dict[str, str] = {
    "Часто задаваемые вопросы": "дополнительные короткие ответы, не пересекающиеся с основным текстом",
    "Ответственная игра": "предупреждение о рисках азартных игр — обязательный дисклеймер для этой тематики",
}

# Средняя длина раздела в словах, для грубой оценки объёма всей страницы —
# atomic answer (~40 слов) + 1-2 абзаца развития. Не точная величина, а ориентир.
_AVG_WORDS_PER_SECTION = 150


def _load(name: str) -> dict:
    return json.loads((_CHECKPOINT_DIR / name).read_text(encoding="utf-8"))


def _significant_words(text: str, stopwords: set[str]) -> set[str]:
    all_stopwords = stopwords | _GENERIC_STOPWORDS
    return {w.lower() for w in _WORD_RE.findall(text) if len(w) >= 4 and w.lower() not in all_stopwords}


def _top3_headings(rows: list[dict]) -> set[str]:
    ranked = sorted(rows, key=lambda r: r.get("impr_pct") or 0, reverse=True)
    return {r["heading"] for r in ranked[:3]}


def _forbidden_competitor_codes(block_a: dict) -> list[str]:
    a2 = block_a.get("a2_catalog", {})
    if not a2.get("available"):
        return []
    codes: list[str] = []
    for cluster in a2.get("data", {}).get("clusters", []):
        if cluster.get("frequency_tier") == "НЕ упоминать":
            codes.extend(cluster.get("main_words", []))
    return codes


def _brand_spelling_variants(block_a: dict) -> list[tuple[str, str]]:
    """
    Общая логика: если главная сущность содержит кириллическое слово, ищем
    среди РЕАЛЬНЫХ поисковых запросов (A.1 matched_queries + A.7 vertices)
    латинское написание того же слова (транслитерация + нечёткое совпадение —
    тот же принцип, что мы чинили в counters.py для Snippet Score). Возвращает
    пары (кириллица, латиница), реально встретившиеся в запросах, а не
    угаданные — если латинского варианта в реальных запросах нет, ничего не
    возвращаем, даже если сущность в принципе транслитерируема.
    """
    cyr_to_lat = {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
        "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
        "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts",
        "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    }

    def _translit(word: str) -> str:
        return "".join(cyr_to_lat.get(ch, ch) for ch in word.lower())

    main_entity = block_a["niche_config"]["entity_frame"]["main_entity"]
    cyr_words = [w for w in _WORD_RE.findall(main_entity) if any(ch in cyr_to_lat for ch in w.lower())]
    if not cyr_words:
        return []

    raw_texts: list[str] = []
    if block_a.get("a1_gsc_axes", {}).get("available"):
        for axis in block_a["a1_gsc_axes"]["data"].get("axes", []):
            raw_texts.extend(axis.get("matched_queries", []))
    if block_a.get("a7_vertices", {}).get("available"):
        raw_texts.extend(v.get("vertex", "") for v in block_a["a7_vertices"]["data"].get("vertices", []))

    latin_tokens = {
        tok.lower() for text in raw_texts for tok in _WORD_RE.findall(text)
        if tok.isascii() and tok.isalpha() and len(tok) >= 3
    }

    variants: list[tuple[str, str]] = []
    for cw in cyr_words:
        translit = _translit(cw)
        match = max(latin_tokens, key=lambda t: SequenceMatcher(None, translit, t).ratio(), default=None)
        if match and SequenceMatcher(None, translit, match).ratio() >= 0.7:
            variants.append((cw, match))
    return variants


def _estimate_word_count(content_rows: list[dict], faq_count: int, baseline_count: int) -> tuple[int, int]:
    sections = len(content_rows) + faq_count + baseline_count
    return sections * _AVG_WORDS_PER_SECTION, int(sections * _AVG_WORDS_PER_SECTION * 1.6)


# Раздел FAQ уже строится из faq_outline (курированные, схлопнутые вопросы —
# см. outline_builder_agent.py) — если skeleton_builder ТОЖЕ выдал типовой
# baseline-раздел "часто задаваемые вопросы", это дубль одной и той же секции
# под двумя разными названиями, а не два разных раздела. Матчим по слову, а не
# по точной строке — заголовок этого baseline-пункта не хардкожен по нише.
_FAQ_BOILERPLATE_KEYWORDS = ("вопрос", "faq")


def _is_faq_boilerplate(heading: str) -> bool:
    low = heading.lower()
    return any(kw in low for kw in _FAQ_BOILERPLATE_KEYWORDS)


def render() -> str:
    block_a = _load("block_a.json")
    block_b = _load("block_b.json")

    niche = block_a["niche_config"]
    entity = niche["entity_frame"]
    target = niche["target"]
    meta = niche["niche"]

    content_rows = [r for r in block_b["skeleton"] if r.get("role") == "content"]
    other_rows = [r for r in block_b["skeleton"] if r.get("role") != "content"]
    top3 = _top3_headings(content_rows)

    forbidden_codes = _forbidden_competitor_codes(block_a)
    brand_variants = _brand_spelling_variants(block_a)

    faq_outline = block_b.get("faq_outline", [])
    baseline_rows = [r for r in other_rows if r.get("role") not in _STRUCTURAL_ROLES]
    if faq_outline:
        baseline_rows = [r for r in baseline_rows if not _is_faq_boilerplate(r["heading"])]
    words_lo, words_hi = _estimate_word_count(content_rows, len(faq_outline), len(baseline_rows))

    lines: list[str] = []

    # --- Общий блок: о странице + тон/стиль (один раз на весь документ) ---
    lines.append(f"# Задание на текст: {target['target_query']}")
    lines.append("")
    lines.append("## О чём страница")
    lines.append(f"- **Тема:** {entity['main_entity']} ({entity['entity_type']})")
    lines.append(f"- **Контекст:** {entity['context']}")
    lines.append(f"- **Тематика:** {meta['vertical']}" + (" — деньги/азартные игры, повышенные требования к точности фактов" if meta.get("is_ymyl") else ""))
    lines.append(f"- **Язык:** {target.get('language', 'ru')}")
    lines.append(f"- **Ориентировочный объём всей страницы:** {words_lo}-{words_hi} слов")
    if brand_variants:
        variant_text = "; ".join(f"«{cyr}» и «{lat}»" for cyr, lat in brand_variants)
        lines.append(
            f"- **Название бренда/продукта встречается в поиске в разных написаниях:** "
            f"{variant_text} — используй оба варианта естественно по тексту, не только один."
        )
    lines.append("")
    lines.append("## Как писать (относится к каждому разделу без исключений)")
    for text in _STYLE_GUIDELINES:
        lines.append(f"- {text}")
    if meta.get("is_ymyl"):
        lines.append(f"- {_MYTH_DEBUNKING_GUIDELINE}")
    if forbidden_codes:
        lines.append(
            "- **Никогда не упоминай эти коды конкурентов** (это чужие промокоды, "
            "случайно всплывшие в анализе выдачи — не факты о нашем продукте): "
            + ", ".join(forbidden_codes) + "."
        )
    lines.append("")

    # --- Content-H2 ---
    lines.append("## Разделы страницы")
    lines.append("")
    for row in content_rows:
        formula = row.get("formula")
        lines.append(f"### {row['heading']}")
        if row.get("gsc_axis_ref"):
            lines.append(f"- **Ключевая тема раздела:** {row['gsc_axis_ref']}")
        if formula in _FORMULA_TO_FORMAT:
            lines.append(f"- **Формат:** {_FORMULA_TO_FORMAT[formula]}")
            if formula in _FORMULA_EXTRA_NOTE:
                lines.append(f"  {_FORMULA_EXTRA_NOTE[formula]}")
        if row["heading"] in top3:
            lines.append(
                "- **Это один из самых важных разделов страницы.** Второе предложение "
                "должно добавлять что-то новое (сравнение, оговорку, пример) — не "
                "повторять то, что уже сказано в первом."
            )
        if row.get("content_brief"):
            lines.append(f"- **О чём писать:** {row['content_brief']}")
        if row.get("must_use_facts"):
            lines.append(f"- **Обязательно использовать:** {'; '.join(row['must_use_facts'])}")
        lines.append("")

    # --- FAQ ---
    if faq_outline:
        lines.append("## FAQ: короткие вопросы-ответы в конце страницы")
        lines.append("")
        for entry in faq_outline:
            lines.append(f"### {entry['question']}")
            lines.append(f"- **О чём писать:** {entry['content_brief']}")
            if entry.get("must_use_facts"):
                lines.append(f"- **Обязательно использовать:** {'; '.join(entry['must_use_facts'])}")
            lines.append("")

    # --- Baseline (FAQ/Методология/Отв.игра/Источники) — стандартный шаблон площадки ---
    if baseline_rows:
        lines.append("## Стандартные разделы площадки (типовой шаблон, содержание всё равно нужно написать)")
        lines.append("")
        for row in baseline_rows:
            purpose = _BASELINE_HEADING_PURPOSE.get(row["heading"], "стандартный раздел площадки")
            lines.append(f"- **{row['heading']}** — {purpose}")
        lines.append("")

    return "\n".join(lines)


if __name__ == "__main__":
    out_path = _CHECKPOINT_DIR / "outline.md"
    out_path.write_text(render(), encoding="utf-8")
    print(f"Сохранено: {out_path}")
