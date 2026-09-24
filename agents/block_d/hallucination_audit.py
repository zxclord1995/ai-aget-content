"""
hallucination_audit.py — код-валидатор Verified_Source (правило 3.11), НЕ агент.

Источник факта — сравнение с Product Fact Sheet (block_a.a5_pfs), это буквально
"проверка, сводимая к сравнению" (ТЗ 2.5) — код, не вопрос к модели. Модель,
которая сгенерировала триплет, не должна сама себе выставлять Verified_Source —
иначе она может "подтвердить" собственную галлюцинацию.

Два осознанных сужения буквального правила 3.11, оба задокументированы, а не
скрыты:

1. SERP-3+/SERP-1-2 (доработано на Этапе 6, после первой версии этого файла).
   collector_competitors.py теперь хранит body_text (полный видимый текст
   сохранённой страницы конкурента, не только заголовки H1-H4) — competitor_body_texts
   передаётся сюда из pipeline.py. Если факт не найден в PFS: считаем, в скольких
   ТЕЛАХ страниц конкурентов буквально встречается заявленное значение (Object,
   либо Subject для именованных DEFINITION) — >=3 совпадения -> SERP-3+ (0.9),
   1-2 -> SERP-1-2 (0.7), 0 -> UNVERIFIED. Поиск буквальный (case-insensitive
   substring, плюс нормализация чисел/единиц — см. _normalize_claim_text ниже).
   Раньше здесь стояла оговорка про "сырой текст без readability-экстракции,
   может содержать меню/футер" — устарела 2026-09-20: agents/block_a/
   collector_competitors.py._extract_body_text теперь делегирует в
   agents/block_a/content_extractor.py.extract_main_text() (custom-селектор по
   домену -> trafilatura -> обход зоны <main>, всегда без nav/header/footer/
   script/style) — тот же body_text уходит и сюда через A.6 CSM, проблема
   решена на уровне сбора данных, не здесь.

2. Не каждый триплет — проверяемое фактическое утверждение. Правило 3.11 само
   перечисляет узкий круг типов ("Что проверяется": TEMPORAL/QUANTITATIVE-факты,
   именованные DEFINITION-продукты, AUTHORSHIP_TRUST) — не весь триплет-граф.
   Триплеты вне этого круга (общее PROPERTY/MECHANICS-описание механики продукта
   без чисел и без имени бренда) не являются внешне проверяемым фактом-утверждением
   и помечаются OWN ("наше описательное утверждение"), а не UNVERIFIED — иначе
   гейт D->E был бы непроходим для ЛЮБОЙ страницы (unverified_triplets проверяет
   ВСЕ триплеты без фильтра по типу, см. schemas/block_d.schema.py). Это прагматичное,
   явно задокументированное решение, не тихая подмена буквы правила.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from schemas import block_d as D
from schemas.common import VerifiedSource

TripletType = D.TripletType

import re

_DIGIT_RE = re.compile(r"\d")
_WS_RE = re.compile(r"\s+")

# Множители словом -> число (2026-09-20, по запросу оператора: буквальная
# substring-сверка ложно уводила в UNVERIFIED факты, правильные по сути, но
# записанные в естественной русской форме с множителем — реальный пример уже
# был в кодовой базе, см. комментарий "17 БК + гарантия 500 млн ₽" в
# agents/block_c/pipeline.py, а PFS хранит числа слитно без множителя
# ("500000000 ₽"). \w* на конце стема ловит падежные окончания
# (миллион/миллиона/миллионов) одним regex'ом вместо перечисления форм.
_MULTIPLIER_RE = re.compile(
    r"(\d[\d\s]*(?:[.,]\d+)?)\s*(миллиард\w*|млрд\.?|миллион\w*|млн\.?|тысяч\w*|тыс\.?)",
    re.IGNORECASE,
)
_MULTIPLIER_VALUES: dict[str, int] = {"миллиард": 1_000_000_000, "млрд": 1_000_000_000,
                                       "миллион": 1_000_000, "млн": 1_000_000,
                                       "тысяч": 1_000, "тыс": 1_000}

# Единицы словом -> канонический символ, тем же способом (падежные окончания
# через \w*) — "10000 рублей"/"10000 руб." и PFS-значение "10000 ₽" должны
# сравниваться как одно и то же значение, а не как разный текст.
_UNIT_STEMS: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"рубл\w*\.?", re.IGNORECASE), "₽"),
    (re.compile(r"процент\w*\.?|проц\.?", re.IGNORECASE), "%"),
)


def _multiplier_key(word: str) -> str:
    low = word.lower().rstrip(".")
    for stem in _MULTIPLIER_VALUES:
        if low.startswith(stem):
            return stem
    return low


def _expand_multiplier(match: "re.Match[str]") -> str:
    raw_number = match.group(1).replace(" ", "").replace(",", ".")
    mult = _MULTIPLIER_VALUES.get(_multiplier_key(match.group(2)))
    if mult is None:
        return match.group(0)
    try:
        value = float(raw_number) * mult
    except ValueError:
        return match.group(0)
    return str(int(value)) if value == int(value) else str(value)


def normalize_claim_text(text: str) -> str:
    """
    Сворачивает частые формы записи чисел/единиц к каноническому виду ДО
    substring-сверки с PFS: "500 млн ₽" -> "500000000 ₽", "10000 рублей" ->
    "10000 ₽", "5 процентов" -> "5%". Не заменяет существующую точную
    сверку — используется КАК ДОПОЛНИТЕЛЬНЫЙ проход в matches_pfs (см. ниже),
    строго расширяет число совпадений, не сужает: факт, совпавший буквально
    и раньше, продолжит совпадать.
    """
    normalized = _MULTIPLIER_RE.sub(_expand_multiplier, text)
    for pattern, canonical in _UNIT_STEMS:
        normalized = pattern.sub(canonical, normalized)
    return normalized


def _has_number_or_date(text: str) -> bool:
    return bool(_DIGIT_RE.search(text))


def _looks_like_named_product(subject: str) -> bool:
    """Эвристика "именованный продукт/акция": заглавная буква не в первом слове."""
    words = subject.split()
    return len(words) > 1 and any(w[0].isupper() for w in words[1:] if w)


def needs_hallucination_check(triplet_type: "TripletType", subject: str, object_: str) -> bool:
    """Правило 3.11, раздел 'Что проверяется': TEMPORAL/QUANTITATIVE (число в Object),
    именованный DEFINITION, TRUST (ближайший аналог AUTHORSHIP_TRUST в нашем 8-типном
    enum, см. rules/block_d_rules.md)."""
    if _has_number_or_date(object_):
        return True
    if triplet_type == TripletType.DEFINITION and _looks_like_named_product(subject):
        return True
    if triplet_type == TripletType.TRUST:
        return True
    return False


def matches_pfs(subject: str, object_: str, pfs_rows: list[dict]) -> bool:
    """
    Буквальное совпадение (case-insensitive substring) с VALUE из A.5 PFS.

    Намеренно НЕ сверяет с parameter (категорией/заголовком строки PFS): триплет
    "программа лояльности Афина" и PFS-строка parameter="Программа лояльности"
    имели бы совпадение по категории, даже когда конкретное имя ("Афина") —
    галлюцинация, а не то, что реально числится в PFS ("VIP-кэшбэк"). Проверяться
    должно именно заявленное значение/имя, а не тема строки.

    Числа сверяются ещё и без пробелов-разрядов (доп. проход ниже): PFS хранит
    суммы слитно ("500000000 ₽" — таким их обычно даёт числовое поле источника),
    а сгенерированный триплет-текст — с пробелами по разрядам ("500 000 000 ₽",
    естественная русская запись числа). Буквальный substring-поиск считал бы это
    разными значениями и заворачивал бы верно сматченный факт в UNVERIFIED — не
    галлюцинация модели, а форматирование. Найдено на реальном прогоне (см. git
    log): банковская гарантия БК проходила по PFS 1-в-1, кроме пробелов.

    Проверка направленная в обе стороны (2026-09-17, реальный прогон): раньше
    смотрели только "value ⊂ триплет" — работает, когда триплет пересказывает
    весь факт своими словами длиннее исходного значения. Но часть PFS-строк сами
    — длинные составные предложения (напр. betcity: "Фрибет действителен 7
    суток, коэффициент ставки до 3.00"), а triplet_generator по 3.11 обязан
    извлекать ИМЕННО заявленное число/условие, не пересказывать всё предложение
    — на выходе триплет с object="до 3.00", который короче PFS-значения. В эту
    сторону "value ⊂ триплет" никогда не совпадёт (длинная строка не может
    поместиться в короткую) — реально верный, буквально взятый из PFS фрагмент
    уходил в UNVERIFIED только из-за направления проверки. min-длина 4 символа
    (после снятия пробелов) — чтобы короткая случайная подстрока триплета
    (типа "и" или "на") не считалась ложным совпадением с любым PFS-значением.

    Множители/единицы словом (2026-09-20): та же логика повторяется ниже на
    normalize_claim_text() от subject/object_/value — "500 млн" и "500000000",
    "10000 рублей" и "10000 знак-валюты" иначе считались бы разными значениями
    чисто из-за формата записи, не из-за реальной галлюцинации модели. Строго
    дополнительный проход, ничего не отбирает у уже работающей сверки выше.
    """
    subject_l, object_l = subject.lower(), object_.lower()
    subject_ns, object_ns = _WS_RE.sub("", subject_l), _WS_RE.sub("", object_l)
    subject_n, object_n = normalize_claim_text(subject_l), normalize_claim_text(object_l)
    subject_nns, object_nns = _WS_RE.sub("", subject_n), _WS_RE.sub("", object_n)
    for row in pfs_rows:
        if not isinstance(row, dict):
            continue
        value = str(row.get("value", "")).lower()
        if not value:
            continue
        if value in object_l or value in subject_l:
            return True
        value_ns = _WS_RE.sub("", value)
        if value_ns and (value_ns in object_ns or value_ns in subject_ns):
            return True
        if len(object_ns) >= 4 and object_ns in value_ns:
            return True
        if len(subject_ns) >= 4 and subject_ns in value_ns:
            return True

        # Дополнительный проход на нормализованном тексте (множители/единицы
        # словом) — см. docstring выше, "Множители/единицы словом".
        value_n = normalize_claim_text(value)
        if value_n in object_n or value_n in subject_n:
            return True
        value_nns = _WS_RE.sub("", value_n)
        if value_nns and (value_nns in object_nns or value_nns in subject_nns):
            return True
        if len(object_nns) >= 4 and object_nns in value_nns:
            return True
        if len(subject_nns) >= 4 and subject_nns in value_nns:
            return True
    return False


def count_competitor_mentions(claim_text: str, competitor_body_texts: list[str]) -> int:
    """В скольких ИЗ переданных body_text буквально (case-insensitive) встречается claim_text."""
    claim_l = claim_text.lower().strip()
    if not claim_l:
        return 0
    return sum(1 for body in competitor_body_texts if body and claim_l in body.lower())


def compute_verified_source(
    *,
    subject: str,
    object_: str,
    triplet_type: "TripletType",
    pfs_rows: list[dict],
    competitor_body_texts: list[str] | None = None,
    provenance_text_span: str | None = None,
) -> "VerifiedSource":
    if not needs_hallucination_check(triplet_type, subject, object_):
        return VerifiedSource.OWN
    if matches_pfs(subject, object_, pfs_rows):
        return VerifiedSource.OSL

    # provenance_text_span (2026-09-21, реальный прогон betboom_promokod_v7):
    # triplet_generator строит Subject/Object как грамматически цельное S-P-O
    # (напр. предикат "имеет" требует винительный падеж — "комиссию", не
    # "комиссия"), даже когда исходный ПАССАЖ уже дословно совпадает с PFS
    # ("комиссия БК 10-40%", именительный). Из-за этого верный, буквально
    # взятый из текста факт уходил в UNVERIFIED не по вине автора текста, а
    # из-за падежного согласования внутри самого триплета. provenance_text_span
    # ("Кусок текста, из которого извлечён факт", schemas/block_d.schema.py) —
    # как раз недословно перестроенный кусок ИСХОДНОГО текста, а не S-P-O —
    # проверяем его тем же буквальным matches_pfs() отдельным проходом (не
    # вместо основной проверки, а В ДОПОЛНЕНИЕ, строго расширяет число
    # совпадений, не сужает — тот же принцип, что у normalize_claim_text выше).
    if provenance_text_span and matches_pfs(provenance_text_span, "", pfs_rows):
        return VerifiedSource.OSL

    claim_text = object_ if _has_number_or_date(object_) else subject
    mentions = count_competitor_mentions(claim_text, competitor_body_texts or [])
    if mentions >= 3:
        return VerifiedSource.SERP_3_PLUS
    if mentions >= 1:
        return VerifiedSource.SERP_1_2
    return VerifiedSource.UNVERIFIED


# ---------------------------------------------------------------------------
# Text-level claims (2026-09-21, по прямому запросу оператора: "есть странные
# расхождения в тексте, не только триплеты") — расширение правила 3.11 на СЫРОЙ
# текст пассажа, не только на 2-4 триплета, которые triplet_generator сам решил
# извлечь с этого H2. До этой правки заявка, не попавшая ни в один триплет
# (или один из НЕСКОЛЬКИХ противоречащих друг другу вариантов одного и того же
# числа на разных H2 одной страницы — напр. "17 лицензированных БК" в LEAD,
# нигде не подтверждённое реальным перечислением брендов по тексту), никогда
# не проверялась — hallucination_audit работал только на уровне Block D.
#
# Тот же принцип буквального substring-сопоставления, что у compute_verified_source
# выше (никакой отдельной NLP-логики), применённый к ДВУМ узким, явно
# сформулированным классам заявок вместо "любое число в тексте" (иначе гейт
# D->E захлебнулся бы в тривиальных числах вроде "3 шага" или "5 дней" в
# пошаговой инструкции, где буквальное совпадение с источником не нужно и не
# ожидается):
#   1. Денежная сумма (₽/%) — риск: цифра гарантии/бонуса/комиссии придумана.
#   2. "N <существительное-риск>" — счёт сущностей, которые нельзя предъявить
#      абстрактно ("17 БК", "11 легальных букмекеров") — риск: цифра не
#      совпадает с тем, что странице ФАКТИЧЕСКИ перечисляет.
# _RISK_COUNT_NOUNS — минимальный список для ниши беттинга этого прогона, не
# исчерпывающий; расширять по мере обнаружения новых паттернов на реальных
# прогонах (тот же путь, каким сложился весь остальной этот файл).
_MONEY_CLAIM_RE = re.compile(r"\d[\d\s]{0,12}\d(?:[.,]\d+)?\s*(?:₽|%)")

_RISK_COUNT_NOUNS = (
    "БК", "букмекер", "букмекерск", "контор", "промокод", "бренд", "оператор", "казино",
    # П21-омонимы (SPEC-перестройка legalbet-text, 1.2 плана внедрения legalbet-skill,
    # library/<vertical>/homonyms.yaml) — до этой правки find_inconsistent_counts вообще
    # не смотрел на числа рядом с этими словами, только на подсчёт СУЩНОСТЕЙ (БК/бренд/...),
    # не на АТРИБУТЫ. Добавлены сюда вместе с параметром homonym_table ниже — без него
    # разные атрибуты под одним словом ("срок отыгрыша" vs "срок жизни фрибета") ложно
    # считались бы противоречием; homonym_table разводит их по (noun_phrase, значение).
    "срок", "депозит", "коэффициент", "купон",
)
# Число сразу перед ПЕРВЫМ словом после себя (не где-то в окне до 4 слов, как
# было раньше — см. докстринг find_text_claims про ложное срабатывание на
# "2026 года промокод бетбум существует": "года" случайно оказывалось внутри
# 4-словного окна ДО настоящего риск-слова "промокод"). Год (19xx/20xx) исключён
# отдельно — количество лицензированных БК не бывает четырёхзначным, а дата в
# начале предложения ("На июль 2026 года...") иначе ловится как "число + слово".
_COUNT_CLAIM_RE = re.compile(r"\b(\d{1,4})\s+([а-яёА-ЯЁ][а-яёА-ЯЁ\-]*)")
_YEAR_RE = re.compile(r"^(19|20)\d{2}$")


def find_text_claims(text: str) -> list[str]:
    """
    Буквальные фрагменты сырого текста пассажа (не триплеты) — денежные суммы
    и "N + риск-существительное сразу после числа" (см. _RISK_COUNT_NOUNS).
    Возвращает найденные подстроки как есть (с небольшим контекстным окном),
    без дедупликации по смыслу — вызывающий код (compute_verified_source_for_text)
    сам решает, что делать с каждой.
    """
    claims: list[str] = []
    for m in _MONEY_CLAIM_RE.finditer(text):
        claims.append(m.group(0).strip())
    for m in _COUNT_CLAIM_RE.finditer(text):
        number, next_word = m.group(1), m.group(2)
        if _YEAR_RE.match(number):
            continue
        if any(noun.lower() in next_word.lower() for noun in _RISK_COUNT_NOUNS):
            claims.append(m.group(0).strip())
    return claims


_ATTRIBUTE_MEANING_PREFIX_LEN = 20  # то же частичное совпадение начала формулировки,
# что и agents/block_c/homonym_check.py::_MEANING_PREFIX_LEN — намеренно тот же принцип.


def find_inconsistent_counts(
    full_page_text: str, *, homonym_table: dict[str, list[str]] | None = None, window: int = 40,
) -> list[str]:
    """
    Внутренняя самосогласованность страницы (не сверка с внешним источником —
    для этого есть compute_verified_source_for_text выше): один и тот же
    noun_phrase ("лицензированных БК", "легальных букмекеров") с РАЗНЫМИ числами
    в разных местах ОДНОЙ страницы — напр. "17 лицензированных БК" в LEAD, нигде
    не подтверждённое фактическим перечислением брендов по тексту (реальный
    прогон legalbet_vse_promokodi, 2026-09-21, редактор поймал это же вручную
    как "заявленная в LEAD цифра... не подтверждается фактическим перечислением").
    Группировка по noun_phrase грубая (без лемматизации/синонимии) — намеренно
    консервативная: лучше пропустить часть реальных расхождений, чем ложно
    сработать на двух РАЗНЫХ по смыслу подсчётах со случайно похожими словами.

    Поведение (BLOCKING/advisory) зависит от вызывающей стороны, не от этой
    функции: agents/block_e/aggregator.py кладёт результат в
    BlockEArtifact.internal_consistency, и orchestrator/gates.py::gate_e_to_publish
    (Ф27) делает его ЖЁСТКИМ блокером безусловно (retry_step=8) — а
    agents/block_d/pipeline.py отдельно зовёт ту же функцию для собственного
    advisory-списка warnings, который никуда не блокирует. Раньше здесь было
    написано "advisory, не блокирует гейт" — верно только для второго вызова,
    не для первого; не полагаться на эту функцию как на источник истины о
    блокировке, смотреть на конкретный вызывающий код.

    homonym_table (П21, 1.2 плана внедрения legalbet-skill; та же структура,
    что agents/block_c/homonym_check.load_homonym_table — term -> список
    формулировок значений) разводит АТРИБУТЫ-омонимы ("срок"/"депозит"/
    "коэффициент"/"купон" — см. _RISK_COUNT_NOUNS выше), у которых одно и то
    же слово называет РАЗНЫЕ параметры (окно сбора серии vs. срок жизни
    фрибета). Без homonym_table такие пары ложно считались бы противоречием.
    Когда noun_phrase содержит известный термин и рядом с КОНКРЕТНЫМ
    вхождением однозначно (ровно одна) находится формулировка значения из
    таблицы — вхождение группируется по (noun_phrase, эта формулировка), не по
    одному noun_phrase на все вхождения термина. Неоднозначные/нераспознанные
    вхождения (0 или >=2 совпавших формулировок в окне) остаются в общей
    группе noun_phrase — тот же консервативный принцип, что и группировка в
    целом: лучше не развести, чем развести и случайно скрыть настоящее
    противоречие.
    """
    by_group: dict[str, set[str]] = {}
    occurrences: dict[str, list[str]] = {}
    for m in _COUNT_CLAIM_RE.finditer(full_page_text):
        number, noun_phrase = m.group(1), m.group(2).strip().lower()
        if _YEAR_RE.match(number):
            continue
        if not any(noun.lower() in noun_phrase for noun in _RISK_COUNT_NOUNS):
            continue

        group_key = noun_phrase
        if homonym_table:
            term = next((t for t in homonym_table if t.lower() in noun_phrase), None)
            if term is not None:
                start = max(m.start() - window, 0)
                end = min(m.end() + window, len(full_page_text))
                window_text = full_page_text[start:end].lower()
                matched = [
                    meaning for meaning in homonym_table[term]
                    if meaning[:_ATTRIBUTE_MEANING_PREFIX_LEN].lower() in window_text
                ]
                if len(matched) == 1:
                    group_key = f"{noun_phrase} :: {matched[0]}"

        by_group.setdefault(group_key, set()).add(number)
        occurrences.setdefault(group_key, []).append(m.group(0).strip())

    return [
        f"{group_key!r}: разные числа в разных местах страницы — {sorted(numbers)} "
        f"(встречи: {occurrences[group_key]})"
        for group_key, numbers in by_group.items()
        if len(numbers) > 1
    ]


def compute_verified_source_for_text(
    claim_text: str, *, pfs_rows: list[dict], competitor_body_texts: list[str] | None = None,
) -> "VerifiedSource":
    """Тот же примитив, что compute_verified_source, но вход — кусок сырого текста
    пассажа (find_text_claims), не S-P-O триплета."""
    if matches_pfs(claim_text, "", pfs_rows):
        return VerifiedSource.OSL
    mentions = count_competitor_mentions(claim_text, competitor_body_texts or [])
    if mentions >= 3:
        return VerifiedSource.SERP_3_PLUS
    if mentions >= 1:
        return VerifiedSource.SERP_1_2
    return VerifiedSource.UNVERIFIED
