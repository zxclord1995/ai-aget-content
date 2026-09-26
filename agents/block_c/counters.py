"""
counters.py — countable-проверки Блока C (ТЗ 2.5: "любая проверка, сводимая к
счёту/сравнению/regex, реализуется в коде на этапе гейта, а не как вопрос к
модели"). Реализует буквально по формулам мастер-промпта 6 из 7 критериев
PassageAuditCriteria (Этап 1): atomic_answer, bm25tp_anchor, citation_groups,
thematic_environment, snippet_sentence_score, antipattern. 7-й критерий (hook) —
частично countable (есть ли второе предложение вообще), качествоhook'а как
"обещания" — семантика, passage_auditor_agent.py (LLM, Этап 5).

Честная оговорка про Snippet Sentence Score (9.1c): формула Score = 0.8*coverage
+ 0.2*phrase_bonus дана в источнике буквально, но САМА формула phrase_bonus в
прочитанной части документа не задокументирована как явный алгоритм — здесь
использована proximity-эвристика (см. docstring compute_snippet_sentence_score).
Это калибруемый компонент, не дословная цитата правила — при желании заменить.
"""

from __future__ import annotations

import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_c as C

_WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)
_DIGIT_RE = re.compile(r"\d")
_SENTENCE_SPLIT_RE = re.compile(r"[.!?\n]+")


def _tokenize(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


# ---------------------------------------------------------------------------
# Нормализация для сравнения query-слов с текстом (правило нормализации запроса,
# Master Prompt §3006): "lowercase, замена латиница<->кириллица для одинаковых
# брендов, ... обрезка русских окончаний". Используется ТОЛЬКО для матчинга
# (query_coverage/phrase_bonus) — не для подсчёта слов/длины текста, где буквальная
# форма важна.
# ---------------------------------------------------------------------------

_CYRILLIC_TO_LATIN = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu",
    "я": "ya",
}

# Длиннее — раньше, чтобы не срезать "а" из "ога" вместо "ого" целиком.
_RU_SUFFIXES = tuple(sorted(
    {"ами", "ями", "ого", "его", "ыми", "ими", "ать", "ять", "еть", "ить",
     "ует", "ется", "тся", "ов", "ев", "ам", "ям", "ах", "ях", "ой", "ей",
     "им", "ым", "го", "му", "ты", "ть", "ся", "ет", "а", "я", "о", "е", "и", "ы", "у", "ю"},
    key=len, reverse=True,
))


def _strip_ru_suffix(word: str) -> str:
    for suf in _RU_SUFFIXES:
        if word.endswith(suf) and len(word) - len(suf) >= 3:
            return word[: -len(suf)]
    return word


def _transliterate(word: str) -> str:
    return "".join(_CYRILLIC_TO_LATIN.get(ch, ch) for ch in word)


def _normalize_for_match(word: str) -> str:
    """lowercase -> обрезка русского окончания (только для кириллицы) -> транслит."""
    w = word.lower()
    if any(ch in _CYRILLIC_TO_LATIN for ch in w):
        w = _strip_ru_suffix(w)
    return _transliterate(w)


def _words_match(a: str, b: str) -> bool:
    """Точное совпадение после нормализации, либо близкое (маркетинговый разнобой
    транслитерации бренда — напр. 'бетбум' -> 'betbum' vs официальное 'betboom',
    ratio=0.77; 'фрибет' -> 'fribet' vs 'freebet', ratio=0.77; 'winline'/'vinlain',
    ratio=0.71). Порог 0.70 откалиброван вручную на реальных парах: держит эти
    матчи и отсекает похожие, но разные слова ('kod'/'god'=0.67, 'depozit'/
    'vizit'=0.50, 'fonbet'/'betboom'=0.46)."""
    if a == b:
        return True
    if not a or not b or min(len(a), len(b)) < 3:
        return False
    return SequenceMatcher(None, a, b).ratio() >= 0.70


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT_RE.split(text) if s.strip()]


def count_words(text: str) -> int:
    return len(_tokenize(text))


def has_number(text: str) -> bool:
    return bool(_DIGIT_RE.search(text))


def has_brand(text: str, brands: list[str]) -> bool:
    low = text.lower()
    return any(b.lower() in low for b in brands)


# ---------------------------------------------------------------------------
# Критерий 1 — Atomic answer (2.2)
# ---------------------------------------------------------------------------


def build_atomic_answer_check(text: str, brands: list[str]) -> "C.AtomicAnswerCheck":
    return C.AtomicAnswerCheck(
        text=text, word_count=count_words(text), has_number_or_fact=has_number(text),
        has_brand=has_brand(text, brands),
    )


# ---------------------------------------------------------------------------
# Критерий 3 — BM25TP-якорь (2.2b)
# ---------------------------------------------------------------------------


def find_bm25tp_anchor(
    text: str,
    axis_name: str,
    vertex_words: list[str],
    axis_word: str,
    thematic_catalog: set[str],
    *,
    max_vertex_gap: int = 3,
    max_axis_distance: int = 5,
    window: int = 10,
) -> "C.Bm25TpAnchorCheck | None":
    """
    Правило 2.2b: находит первое предложение текста, где слова вершины стоят
    плотно (gap<=3 между соседними словами), осевое слово — не дальше 5 слов от
    ближайшего слова вершины. Возвращает None, если ни одно предложение не
    подходит (это НЕ ошибка формата — гейт C->D сам решит, что делать).
    """
    vertex_words_l = [w.lower() for w in vertex_words]
    axis_word_l = axis_word.lower()
    thematic_l = {w.lower() for w in thematic_catalog}

    for sentence in split_sentences(text):
        words = _tokenize(sentence)
        positions: list[int] = []
        pos = -1
        ok = True
        for vw in vertex_words_l:
            found = None
            for j in range(pos + 1, len(words)):
                if words[j] == vw:
                    found = j
                    break
            if found is None or (pos >= 0 and (found - pos - 1) > max_vertex_gap):
                ok = False
                break
            positions.append(found)
            pos = found
        if not ok or not positions:
            continue

        vertex_start, vertex_end = positions[0], positions[-1]
        axis_positions = [i for i, w in enumerate(words) if w == axis_word_l]
        if not axis_positions:
            continue
        axis_distance = min(min(abs(ap - vertex_start), abs(ap - vertex_end)) for ap in axis_positions)
        if axis_distance > max_axis_distance:
            continue

        center = (vertex_start + vertex_end) // 2
        window_words = words[max(0, center - window) : center + window + 1]
        thematic_found = {w for w in window_words if w in thematic_l}

        return C.Bm25TpAnchorCheck(
            gsc_axis_ref=axis_name,
            anchor_sentence=sentence,
            vertex_words_max_gap=max_vertex_gap,
            axis_word_distance_from_vertex=axis_distance,
            thematic_words_in_10w=len(thematic_found),
        )
    return None


# ---------------------------------------------------------------------------
# Критерий 4 — Цитатные группы (2.2c, буквальный count по 4.1f)
# ---------------------------------------------------------------------------


def count_citation_occurrences(full_text: str, phrase: str) -> int:
    """Правило 4.1f: case-insensitive, непрерывная последовательность слов (не разбитая)."""
    words = _tokenize(full_text)
    phrase_words = _tokenize(phrase)
    n = len(phrase_words)
    if n == 0:
        return 0
    return sum(1 for i in range(len(words) - n + 1) if words[i : i + n] == phrase_words)


def min_required_occurrences(impr_sum: int) -> int:
    """Минимумы буквальных вхождений по impr-весу (правило 4.1f, таблица)."""
    if impr_sum >= 10_000:
        return 5
    if impr_sum >= 1_000:
        return 3
    if impr_sum >= 500:
        return 2
    if impr_sum >= 200:
        return 1
    return 0


# ---------------------------------------------------------------------------
# Критерий 5 — Окружение ключа в ±10w тематическими словами (2.5b)
# ---------------------------------------------------------------------------


def find_thematic_environment(
    text: str, keyword: str, thematic_catalog: set[str], window: int = 10
) -> list["C.ThematicEnvironmentCheck"]:
    """
    Пустой thematic_catalog (A.2 недоступна на проекте) намеренно возвращает [],
    а не список из "найдено, но unsatisfied": без каталога T1-Tn попросту нечем
    проверять окружение — манипулировать unsatisfied-записями значило бы ложно
    штрафовать пассаж за отсутствие источника, а не за реальное качество текста
    (тот же принцип non-blocking-when-unavailable, что у gate_a_to_b).
    """
    if not thematic_catalog:
        return []

    words = _tokenize(text)
    keyword_words = _tokenize(keyword)
    n = len(keyword_words)
    if n == 0:
        return []
    thematic_l = {w.lower() for w in thematic_catalog}

    results = []
    for i in range(len(words) - n + 1):
        if words[i : i + n] != keyword_words:
            continue
        window_words = words[max(0, i - window) : i] + words[i + n : i + n + window]
        found = sorted({w for w in window_words if w in thematic_l})
        results.append(C.ThematicEnvironmentCheck(keyword_occurrence=f"{keyword} @ {i}", thematic_words_found=found))
    return results


# ---------------------------------------------------------------------------
# Критерий 6 — Snippet Sentence Score (9.1c)
# ---------------------------------------------------------------------------


def _best_match(word: str, norm_query: set[str]) -> str | None:
    """Слово текста может закрывать НЕ БОЛЕЕ ОДНОГО слова запроса за раз — иначе
    ломается инвариант sliding-window в _min_window_span (окно короче need)."""
    if word in norm_query:
        return word
    best_q, best_ratio = None, 0.0
    for q in norm_query:
        if min(len(word), len(q)) < 3:
            continue
        ratio = SequenceMatcher(None, word, q).ratio()
        if ratio >= 0.70 and ratio > best_ratio:
            best_q, best_ratio = q, ratio
    return best_q


def _min_window_span(norm_words: list[str], norm_query: set[str]) -> int | None:
    """Длина кратчайшего непрерывного окна, содержащего >=1 совпадение (см.
    _best_match — точное или близкое после нормализации) КАЖДОГО слова запроса
    (classic sliding-window), а не разброс между ПЕРВЫМ и ПОСЛЕДНИМ вхождением по
    всему предложению — иначе случайный повтор одного из слов запроса далеко в
    конце предложения растягивал бы span на весь текст, даже если рядом со стартом
    уже стоит плотная фраза."""
    need = len(norm_query)
    matched_at = [_best_match(w, norm_query) for w in norm_words]
    counts: dict[str, int] = {}
    have = 0
    left = 0
    best: int | None = None
    for right, q in enumerate(matched_at):
        if q is not None:
            counts[q] = counts.get(q, 0) + 1
            if counts[q] == 1:
                have += 1
        while have == need:
            window = right - left + 1
            if best is None or window < best:
                best = window
            lq = matched_at[left]
            if lq is not None:
                counts[lq] -= 1
                if counts[lq] == 0:
                    have -= 1
            left += 1
    return best


def compute_snippet_sentence_score(sentence: str, query_words: list[str]) -> "C.SnippetSentenceScoreCheck":
    """
    Score = 0.8*query_coverage + 0.2*phrase_bonus. query_coverage — буквально по
    правилу (доля уникальных слов запроса, найденных в предложении), но сравнение
    идёт после нормализации (Master Prompt §3006: lowercase, латиница<->кириллица
    для брендов, обрезка русских окончаний — см. _normalize_for_match/_words_match),
    а не по буквальному токену — иначе "промокоды"/"промокод" или "BetBoom"/"бетбум"
    считались бы разными словами. query_words может содержать МНОГОСЛОВНЫЕ фразы
    (напр. axis_keywords из Block A: "для старых пользователей") — каждая фраза
    разбивается на отдельные слова через _tokenize перед сравнением, иначе фраза
    с пробелом не совпала бы ни с одним токеном предложения буквально никогда.
    phrase_bonus — наша proximity-эвристика (формула не задана источником буквально,
    см. докстринг модуля): 1.0, если все слова запроса присутствуют И стоят плотным
    блоком без чужих слов между собой хотя бы в ОДНОМ месте предложения (кратчайшее
    окно, не разброс по всему предложению — см. _min_window_span); убывает с
    "разрежённостью" этого лучшего окна.
    """
    words = _tokenize(sentence)
    norm_words = [_normalize_for_match(w) for w in words]
    flat_query_words = [tok for item in query_words for tok in _tokenize(item)]
    norm_query = {_normalize_for_match(w) for w in flat_query_words}

    present = {q for q in norm_query if any(_words_match(q, w) for w in norm_words)}
    query_coverage = len(present) / len(norm_query) if norm_query else 0.0

    phrase_bonus = 0.0
    if norm_query and present == norm_query:
        span = _min_window_span(norm_words, norm_query)
        if span is not None:
            phrase_bonus = min(1.0, max(0.0, 1.0 - (span - len(norm_query)) / max(span, 1)))

    return C.SnippetSentenceScoreCheck(query_coverage=round(query_coverage, 4), phrase_bonus=round(phrase_bonus, 4))


def best_snippet_sentence_score(text: str, query_words: list[str]) -> "C.SnippetSentenceScoreCheck":
    """
    Правило 9.1c: 'первое предложение пассажа = фраза с максимальной Score' — берём
    максимум по тексту. query_words — осевые СЛОВА (см. AxisGroupingResult.axis_keywords
    в classifier_agent.py: "Осевые слова, отличающие хвост от вершины") — все они
    требуются вместе в одном предложении (см. compute_snippet_sentence_score), это
    НЕ список альтернативных формулировок. Если classify_axes вернул фразу вместо
    одного слова — это несоответствие контракту поля, чинить в classifier_agent.py
    (user_content), не здесь.
    """
    sentences = split_sentences(text)
    if not sentences:
        return compute_snippet_sentence_score("", query_words)
    return max((compute_snippet_sentence_score(s, query_words) for s in sentences), key=lambda c: c.score)


# ---------------------------------------------------------------------------
# Критерий 7 — Антипаттерны (2.6b)
# ---------------------------------------------------------------------------


def count_antipatterns(
    text: str, competitor_codes: list[str], competitor_brands: list[str]
) -> "C.AntipatternCheck":
    """
    Без структурной разметки "сравнительный контекст = внутри таблицы сравнения"
    все найденные упоминания брендов относятся к outside_comparison — консервативно
    (может дать false positive на реально уместных упоминаниях в таблице; уточнение
    контекста — задача pipeline.py, у которого есть структура таблиц Skeleton).
    """
    low = text.lower()
    promo_count = sum(low.count(code.lower()) for code in competitor_codes if code)
    brand_count = sum(low.count(brand.lower()) for brand in competitor_brands if brand)
    return C.AntipatternCheck(
        competitor_promo_codes_mentioned=promo_count,
        competitor_brands_in_comparison_context=0,
        competitor_brands_outside_comparison=brand_count,
    )


# ---------------------------------------------------------------------------
# Правило 2.8 — технические метки (использует константу из block_c.schema.py)
# ---------------------------------------------------------------------------


def check_technical_markers(text: str) -> "C.TechnicalMarkersCheck":
    matched = [p for p in C.TECHNICAL_MARKER_PATTERNS if re.search(p, text)]
    return C.TechnicalMarkersCheck(is_clean=not matched, matched_patterns=matched)


# ---------------------------------------------------------------------------
# Правило 2.7b — 6 стратегических мест
# ---------------------------------------------------------------------------


def check_strategic_place(place: "C.StrategicPlace", place_text: str, query_words: list[str]) -> "C.StrategicPlaceCheck":
    words = _tokenize(place_text)
    unique_query = {w.lower() for w in query_words}
    present_once = bool(unique_query) and all(words.count(qw) == 1 for qw in unique_query)
    return C.StrategicPlaceCheck(place=place, query_words_present_once=present_once)


# ---------------------------------------------------------------------------
# Правило 4.1e — длина Title (справочно, дублирует computed property схемы,
# но как отдельная функция удобнее вызывать из пайплайна/чек-листа Блока E)
# ---------------------------------------------------------------------------


def title_length_ok(title: str) -> bool:
    return 60 <= len(title) <= 70


def meta_description_length_ok(meta_description: str) -> bool:
    return 140 <= len(meta_description) <= 160


# 2026-09-26 (реальный прогон legalbet_freebet_bez_depozita): обрезка по границе
# слова не значит обрезка по границе МЫСЛИ — «...разрешают ставку на» технически
# кончается целым словом «на», но повисает без объекта, читается как обрыв.
# Список — короткие служебные части речи, которые никогда не бывают последним
# словом законченной фразы (предлоги/союзы/частицы); если после обрезки строка
# заканчивается на одно из них — режем ещё на слово назад, рекурсивно.
_DANGLING_TRAILING_WORDS = frozenset({
    "на", "в", "с", "со", "к", "ко", "от", "до", "из", "изо", "по", "за", "для",
    "у", "о", "об", "обо", "под", "над", "при", "про", "без", "через", "между",
    "и", "а", "но", "или", "не", "ни", "что", "как", "чтобы", "если", "то", "же",
})


def _fit_length(text: str, min_len: int, max_len: int, pad_suffix: str) -> str:
    """
    Гарантирует ВЕРХНЮЮ границу [<=max_len] символов: обрезает по границе слова,
    если длиннее max_len, и дополнительно не даёт последнему словом остаться
    предлогом/союзом (см. _DANGLING_TRAILING_WORDS). Для нижней границы добавляет
    pad_suffix РОВНО ОДИН РАЗ (не зацикливая) — если черновик всё ещё короче
    min_len после одного дополнения, возвращает как есть: искусственное
    повторение одной и той же фразы для добора длины выглядело бы как keyword
    stuffing, а это хуже, чем формально короткий title/meta (недобор длины —
    некритичный пункт чек-листа Блока E, не блокер). Черновик LLM не обязан сам
    попасть в диапазон — это гарантирует код, а не просьба к модели "уложись в
    N символов" (ТЗ 2.5: countable — код).
    """
    text = text.strip()
    if len(text) > max_len:
        # rsplit(" ", 1)[0] отбрасывает последний фрагмент целиком — он почти
        # всегда обрублен посередине слова самой границей max_len, чинить нечего.
        words = text[:max_len].rsplit(" ", 1)[0].split(" ")
        while len(words) > 1 and words[-1].strip(".,:;!?—-\"'»").lower() in _DANGLING_TRAILING_WORDS:
            words.pop()
        truncated = " ".join(words)
        return truncated if len(truncated) >= min_len else text[:max_len]
    if len(text) < min_len and pad_suffix:
        padded = f"{text} {pad_suffix}".strip()
        text = padded[:max_len] if len(padded) > max_len else padded
    return text


def fit_title_length(title_draft: str, fallback_suffix: str = "актуально") -> str:
    return _fit_length(title_draft, 60, 70, fallback_suffix)


def fit_meta_description_length(meta_draft: str, fallback_suffix: str = "Проверенная информация.") -> str:
    return _fit_length(meta_draft, 140, 160, fallback_suffix)


def count_long_dashes(text: str) -> int:
    """SPEC Часть 4 п.8 — длинное тире (—) как маркер AI-почерка. Сырой счётчик,
    без allow-list: интерпретация порога (у legalbet — <=5 на весь текст) —
    дело гейта/оператора, не этой функции."""
    return text.count("—")


def count_yo_letter(text: str) -> int:
    """SPEC Часть 4 п.8 — буква 'ё' вне названий брендов. Сырой счётчик без
    распознавания брендов (у нас нет надёжного allow-list на уровне этой
    чистой функции) — 0 для текста без 'ё' тривиально проходит, ненулевое
    значение гейт интерпретирует с учётом брендов ниши, не эта функция."""
    return text.count("ё") + text.count("Ё")
