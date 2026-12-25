"""
LLM-агент Блока B — строит ТОЛЬКО content-H2 (из осей A.1 с классами 1.4h,
допустимыми для роли H2, + GAP-driven H2 из A.11). Baseline/5.1f/5.1h строки —
шаблоны, их строит baseline_builder.py (код), не этот агент (ТЗ 2.5).

Семантическая часть, которую не свести к правилу-таблице:
  - Формулировка самого заголовка H2 (не просто название оси — читаемый заголовок,
    закрывающий query-pattern, проходящий тест на дубли "понятен без контекста").
  - Выбор формулы F1-F9 (9.1) — какая формула подходит под intent оси.
  - Определение fanout_axis_type (1.6) — к какой из 8 fan-out осей относится H2.

Тот же контракт и та же оговорка про непроверенность вживую, что у
agents/block_a/classifier_agent.py — см. его докстринг, здесь не повторяется.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from agents import headless_claude as headless_claude_mod
from agents import model_transport

_RULES_PATH = Path(__file__).resolve().parent.parent.parent / "rules" / "block_b_rules.md"

# opus-5 -> sonnet-5 (2026-09-17, по запросу оператора — тиринг моделей по
# затратам сессии): построение skeleton — структурная задача со строгим
# форматом ответа (SkeletonBuildResult) и явно заданными правилами в system
# prompt целиком, не открытое творческое письмо — тот же класс задачи, что уже
# отдан sonnet у triplet_generator_agent.py. Ошибку здесь и так ловит гейт
# V1-V4 (skeleton_validator.py) и штатно уводит в retry, а не тихо портит
# страницу — понижение модели не отключает защиту, только меняет её стоимость.
DEFAULT_MODEL = "claude-sonnet-5"

# 2026-09-30, по прямому запросу оператора (аудит промпта — тот же класс правки,
# что 2026-09-28 у passage_writer_agent.py): роль+пример добавлены ТОЛЬКО здесь,
# не в rules/block_b_rules.md напрямую — файл общий с outline_builder_agent.py
# (второй вызов, другая задача: не строит структуру, только раздаёт факты/бриф
# по уже готовым заголовкам), роль "архитектор структуры" ему не подходит.
_ROLE_PREAMBLE = """# Роль

Ты — ведущий SEO-архитектор контента. Строишь структуру (Skeleton) страницы букмекерской конторы: какие H2/H3 нужны, к какой поисковой оси и формуле пассажа (F1-F9) привязан каждый. Структура — синтез реальных данных (спрос, топ-5 конкурентов, подтверждённые пробелы), не сочинение тем по общим знаниям о нише.

# Пример (другой бренд — только принцип, не для копирования формулировок)

Хорошо: H2 «Как активировать промокод БК Пример» — обоснован темой конкурента (такой же H2 встречается у 2 из 5 топовых страниц) И GSC-осью «при регистрации» (impr 15%). Почему хорошо: заземлён сразу на два независимых источника из четырёх разрешённых правилом "A.6 CSM — обязательное заземление".

Плохо: H2 «Отзывы игроков о БК Пример» — тема звучит уместно для беттинга, но не привязана ни к одной оси A.1, ни к GAP-предложению, ни к теме конкурента. Почему плохо: ровно тот случай, который правило A.6 CSM запрещает явно — "звучит уместно" не считается источником, если ни один из четырёх разрешённых не подтверждает тему.

---

"""


# rules/block_b_rules.md общий с outline_builder_agent.py — правило 2.5
# (FAQ-дедуп по осям) целиком его работа, skeleton_builder к FAQ не имеет
# отношения (баланс страницы и content-H2 — его единственная забота).
_EXCLUDED_RULE_HEADER_RE = re.compile(r"^## Правило 2\.5\b")


def _filter_rules_for_skeleton_builder(full_rules_md: str) -> str:
    sections = re.split(r"(?m)(?=^## )", full_rules_md)
    kept = [s for s in sections[1:] if not _EXCLUDED_RULE_HEADER_RE.match(s)]
    return "# Правила Блока B для построения структуры — срез под эту роль\n\n" + "".join(kept).strip() + "\n"


def load_rules_slice() -> str:
    return _ROLE_PREAMBLE + _filter_rules_for_skeleton_builder(_RULES_PATH.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Структурированный формат ответа
# ---------------------------------------------------------------------------


class SkeletonContentRow(BaseModel):
    model_config = {"extra": "forbid"}

    heading: str = Field(..., description="Читаемый H2, проходит тест на дубли")
    level: str = Field("H2", description="'H2' или 'H3'")
    gsc_axis_ref: str | None = Field(None, description="Название оси из A.1, которую закрывает H2")
    fanout_axis_type: str = Field(
        ...,
        description="Одна из 8 осей 1.6: definitional/comparative/procedural/conditional/"
        "restrictive/quantitative/trust/next_step",
    )
    formula: str = Field(..., description="Формула F1-F9 (правило 9.1)")


class SkeletonBuildResult(BaseModel):
    model_config = {"extra": "forbid"}

    rows: list[SkeletonContentRow]


# ---------------------------------------------------------------------------
# Клиент — протокол + реальная реализация + stub
# ---------------------------------------------------------------------------


# Baseline-секции, которые code (baseline_builder.build_baseline_rows) добавляет ВСЕГДА
# для YMYL — не зависят от product_pivot, поэтому не дублировать их в Skeleton всегда.
_ALWAYS_RESERVED_HEADINGS = ("FAQ", "Методология проверки", "Ответственная игра", "Источники")

# Product-YMYL/Decision-Support секции (5.1f/5.1h) — code добавляет их, ТОЛЬКО когда
# product_pivot != NONE (baseline_builder.build_product_ymyl_rows/build_decision_support_rows).
# Раньше этот список был захардкожен в промпте безусловно — на hub/каталожной странице
# с product_pivot=NONE code их не добавляет вообще, а промпт всё равно запрещал модели их
# писать => реальная находка: одобренный (ACCEPTED) accepted_gap_h2 "Преимущества и
# недостатки..." был отброшен моделью, решившей, что это дубль зарезервированного
# заголовка, которого на самом деле в этом прогоне никто не добавит. Теперь список
# передаётся условно, вызывающей стороной (agents/block_b/pipeline.py) — она знает
# product_pivot этой страницы.
PRODUCT_PIVOT_RESERVED_HEADINGS = (
    "Сравнение с другими вариантами", "Преимущества и недостатки", "Службу поддержки",
    "Когда не стоит брать",
)


def _format_competitor_block(competitor_headings: list[dict]) -> str:
    """
    Сырые H2/H3 топ-5 конкурентов (A.6 CSM) — главный источник заземления структуры
    (2026-09-20, по прямому запросу оператора: модель уходила в "аишные" заголовки,
    не привязанные к реальной структуре топ-5 SERP, потому что раньше их вообще не
    видела — см. docstring _competitor_headings_from_block_a в agents/block_b/pipeline.py).
    Ничего не урезаем: сколько заголовков реально извлечено из A.6, столько и показываем.
    """
    def _fmt_heading(h: dict) -> str:
        level = h.get("level")
        tag = f"H{level}" if level else "H?"
        cls = h.get("heading_class")
        axis = h.get("mapped_axis")
        if cls == "SEMANTIC" and axis:
            suffix = f" [ближайшая наша ось: {axis!r}]"
        elif cls == "STRUCTURAL":
            suffix = " [STRUCTURAL — не содержательная тема, не заимствовать]"
        else:
            suffix = ""
        return f"  {tag}: {h['heading_text']}{suffix}"

    blocks = [
        f"### {c.get('competitor_name', '?')} ({c.get('main_url', '')})\n"
        + "\n".join(_fmt_heading(h) for h in c.get("headings", []))
        for c in competitor_headings
    ]
    return (
        "\n\nСЫРАЯ СТРУКТУРА ТОП-5 КОНКУРЕНТОВ ИЗ ВЫДАЧИ (A.6 CSM, полный список H2/H3 "
        "без урезания) — ЭТО ГЛАВНЫЙ ИСТОЧНИК ПРАВДЫ ДЛЯ СТРУКТУРЫ СТРАНИЦЫ, не общие "
        "знания о нише:\n\n" + "\n\n".join(blocks)
        + "\n\nЖЁСТКОЕ ПРАВИЛО: каждый твой content-H2 обязан быть обоснован ХОТЯ БЫ ОДНИМ "
        "из источников: (а) обязательная/KEEP_CONVERSION/NICHE_DIFFERENTIATOR ось A.1 ниже, "
        "(б) одобренное GAP-предложение (A.11) ниже, (в) пункт Page Intent Set (A.17), ИЛИ "
        "(г) тема, которую по смыслу (не обязательно дословно) раскрывает ХОТЯ БЫ ОДИН из "
        "топ-5 конкурентов выше (заголовок с классом SEMANTIC). ЗАПРЕЩЕНО добавлять H2 "
        "только потому, что тема 'звучит уместно для ниши' — если её нет ни в одном из "
        "источников (а)-(г), не включай её вообще, даже для добора числа H2 до нормы "
        "диапазона (см. ниже про минимум/максимум) — в этом случае верни меньше H2, чем "
        "нижняя граница нормы, это ожидаемый и правильный исход, не ошибка."
    )


def build_skeleton_user_content(
    *,
    axes: list[dict],
    vertex_hints: list[str],
    accepted_gap_h2: list[dict],
    target_query: str,
    target_h2_count: tuple[int, int] | None = None,
    reserved_headings: list[str] | None = None,
    intent_candidates: list[dict] | None = None,
    competitor_headings: list[dict] | None = None,
) -> str:
    mandatory_axes = [a for a in axes if a.get("class_1_4h") in {"MANDATORY_H2", "MANDATORY_MID"}]
    niche_axes = [a for a in axes if a.get("class_1_4h") == "NICHE_DIFFERENTIATOR"]
    keep_conversion_axes = [a for a in axes if a.get("class_1_4h") == "KEEP_CONVERSION"]
    global_topic_axes = [a for a in axes if a.get("class_1_4h") == "GLOBAL_TOPIC"]
    # Гейт V2 (skeleton_validator.py) требует точку входа для ЛЮБОЙ оси с impr>=2%,
    # независимо от класса 1.4h — а классы MANDATORY_*/KEEP_CONVERSION/NICHE_
    # DIFFERENTIATOR выше не исчерпывают все оси с таким весом: ось может быть
    # классифицирована как OPTIONAL (или другим классом вне этого списка) и при
    # этом иметь impr>=2% — тогда она не появлялась нигде в промпте, и гейт V2
    # падал не из-за ошибки модели, а из-за того, что ей физически не показали,
    # что эту ось вообще нужно закрыть (реальный кейс 2026-09-16: ось
    # "региональность (Россия/РФ)", impr=3.48%, класс OPTIONAL). Отдельный
    # список ниже — те же 2%, что и у самого гейта, а не догадка.
    #
    # GLOBAL_TOPIC ИСКЛЮЧЕНА отсюда намеренно (2026-09-21, реальный прогон
    # legalbet_vse_promokodi: ось "ставки на спорт", impr=8.05%, GLOBAL_TOPIC —
    # 2 попытки подряд с идентичным провалом V1). Правило 1.4h для GLOBAL_TOPIC
    # прямо предписывает "растворить в H1/LEAD", а V1_VALID_H2_CLASSES
    # (schemas/block_b.schema.py) НЕ включает GLOBAL_TOPIC — раньше промпт всё
    # равно требовал H2/H3 под неё (через это же gate_required_axes), гейт V1
    # гарантированно это отклонял: одна и та же ось получала два взаимоисключающих
    # требования из двух правил разом. Теперь V2 (skeleton_validator.validate_v2)
    # тоже не требует точку входа для GLOBAL_TOPIC — см. её докстринг.
    _shown_axis_names = {
        a["axis_name"] for a in mandatory_axes + keep_conversion_axes + niche_axes + global_topic_axes
    }
    gate_required_axes = [
        a for a in axes
        if a.get("impr_pct", 0) >= 2 and a["axis_name"] not in _shown_axis_names
    ]

    global_topic_block = ""
    if global_topic_axes:
        global_topic_block = (
            "\n\nЭти оси — общая тема всей страницы (класс GLOBAL_TOPIC, значимый impr, "
            "но мало кто из конкурентов делает под них отдельный раздел): НЕ строй под них "
            "отдельный H2/H3 — само их значение уже будет естественно видно через LEAD и "
            "остальные content-H2 страницы, не через выделенный раздел:\n"
            + "\n".join(f"- {a['axis_name']} (impr={a.get('impr_pct')}%)" for a in global_topic_axes)
        )

    reserved = list(_ALWAYS_RESERVED_HEADINGS) + list(reserved_headings or [])

    intent_block = ""
    if intent_candidates:
        intent_block = (
            "\n\nPage Intent Set из библиотеки интентов (intent_library/) — покрытие РЕАЛЬНО "
            "проверено по GSC/заголовкам конкурентов/PAA через trigger_rules (не догадка модели). "
            "ОБЯЗАТЕЛЬНО включи H2 (или H3, если decision=KEEP_CONVERSION и по объёму уместнее) "
            "на КАЖДЫЙ пункт ниже — ДОПОЛНИТЕЛЬНО к осям и gap-предложениям выше, не вместо них. "
            "РОВНО ОДИН H2/H3 на один intent_id — если для интента напрашивается несколько похожих "
            "формулировок (напр. 'почему не работает' и 'что делать если не начислили' — оба "
            "diagnostic), это ОДИН И ТОТ ЖЕ H2: выбери одну ёмкую формулировку, покрывающую все "
            "эти под-случаи внутри пассажа, не создавай второй H2 с тем же intent_id — задваивание "
            "ломает структурный баланс (V4) и является тем же дублированием контента, что "
            "правило 1.5 запрещает для gap-предложений. Поле formula в твоём ответе для этих H2 "
            "ДОЛЖНО совпадать с указанной ниже — не выбирай свою формулу, она уже определена "
            "библиотекой по реальным данным. В gsc_axis_ref для ЭТИХ строк укажи буквально сам "
            "intent_id (напр. 'diagnostic'), а не имя оси — так видно происхождение H2 в "
            "дальнейшем аудите:\n"
            + "\n".join(
                f"- intent_id={c['intent_id']!r} [{c['decision']}, formula={c['default_formula']}]: "
                f"{c['description']}"
                for c in intent_candidates
            )
        )
        if any(c["default_formula"] == "F5" for c in intent_candidates):
            intent_block += (
                "\n\nВАЖНО про budget правила V4 (5.1e): среди пунктов выше есть intent с formula=F5 "
                "(причинно-условный) — он УЖЕ резервирует единственный доступный слот "
                "fanout_axis_type=conditional (норма V4: 0-1 на всю страницу). НЕ присваивай "
                "fanout_axis_type=conditional НИКАКОМУ другому H2 в своём ответе (ни осевому, ни "
                "gap-предложению), даже если conditional кажется естественным выбором — для них "
                "выбери другой подходящий тип (restrictive/procedural/next_step и т.п.). Слот занят "
                "библиотечным интентом, повторно его использовать нельзя."
            )

    count_line = ""
    if target_h2_count:
        lo, hi = target_h2_count
        count_line = (
            f"\n\nИтоговое число content-H2 должно быть в диапазоне {lo}-{hi} — норма для этого "
            f"типа страницы. Обязательные оси и ВСЕ одобренные H2-предложения ниже — это МИНИМУМ, "
            f"не потолок: включи их все ДОПОЛНИТЕЛЬНО друг к другу, ни одно не должно вытеснить "
            f"другое. Если после этого итог меньше {lo} — добери недостающее из "
            f"NICHE_DIFFERENTIATOR осей или вершин-подсказок, не сокращай обязательный список.\n\n"
            f"ВАЖНО про добор (когда обязательных осей/gap-предложений не хватает на {lo}): "
            f"добираемый H2 обязан ОДНОВРЕМЕННО быть темой, за которой реально приходят ИМЕННО "
            f'на страницу с запросом {target_query!r} — не общей темой ниши, которая живёт на '
            f"СВОЕЙ отдельной странице (конкретный бонус/промокод/приложение конкретного "
            f"бренда, объяснение налогов, порядок жалобы, кто под ограничением, вид спорта — "
            f"это темы других страниц, если только сам главный запрос не про них буквально), "
            f"И иметь соответствие (хотя бы у одного из топ-5) в разделе 'СЫРАЯ СТРУКТУРА "
            f"ТОП-5 КОНКУРЕНТОВ' выше — если раздел присутствует. Если качественных кандидатов, "
            f"удовлетворяющих обоим условиям, меньше, чем не хватает до {lo} — верни меньше H2, "
            f"чем норма: не заполняй диапазон темами не по адресу и не по конкурентам."
        )

    gate_required_block = ""
    if gate_required_axes:
        gate_required_block = (
            "\n\nЕщё оси, ОБЯЗАННЫЕ получить точку входа (H2 ИЛИ H3 с gsc_axis_ref, "
            "указывающим точно на эту ось) — их impr>=2%, поэтому это жёсткое условие "
            "гейта, а не рекомендация, хотя ниже они не в основном списке MANDATORY_*/"
            "KEEP_CONVERSION (другая классификация 1.4h не отменяет это условие):\n"
            + "\n".join(f"- {a['axis_name']} (impr={a.get('impr_pct')}%)" for a in gate_required_axes)
        )

    competitor_block = _format_competitor_block(competitor_headings) if competitor_headings else ""

    return (
        f"Главный запрос страницы: {target_query!r}."
        + competitor_block
        + f"\n\nОбязательные оси (MANDATORY_H2/MANDATORY_MID) — каждая обязана получить H2/H3:\n"
        + "\n".join(f"- {a['axis_name']} (impr={a.get('impr_pct')}%)" for a in mandatory_axes)
        + gate_required_block
        + global_topic_block
        + "\n\nKEEP_CONVERSION оси (обязательны несмотря на низкий impr):\n"
        + "\n".join(f"- {a['axis_name']}" for a in keep_conversion_axes)
        + (
            f"\n\nВАЖНО про V4 (5.1e): норма — не больше 2 KEEP_CONVERSION H2 на "
            f"странице, а осей выше {len(keep_conversion_axes)}. Не пытайся впихнуть "
            f"все {len(keep_conversion_axes)} как H2 — гейт это отклонит. Возьми H2 "
            f"только для 1-2 самых заметных (выбирай по impr, если он не у всех "
            f"одинаково мал — по своей оценке значимости для читателя), остальные "
            f"KEEP_CONVERSION оси ОБЯЗАНЫ получить точку входа (V3 это требует "
            f"безусловно), но level=\"H3\", не H2 — не пропускай их, просто понизь "
            f"уровень заголовка."
            if len(keep_conversion_axes) > 2 else ""
        )
        + "\n\nNICHE_DIFFERENTIATOR оси (опционально, 0-2 штуки):\n"
        + "\n".join(f"- {a['axis_name']}" for a in niche_axes)
        + "\n\nВершины-подсказки для формулировки заголовков (A.7):\n"
        + "\n".join(f"- {v}" for v in vertex_hints[:15])
        + "\n\nH2-предложения, одобренные человеком по итогам GAP-анализа конкурентов (A.11) — "
        "содержание КАЖДОГО обязано попасть на страницу без исключения, но НЕ обязательно "
        "отдельным H2 (см. финальную проверку на семантические дубли ниже — если тема "
        "пересекается с другим твоим H2, слей их в один, не выбрасывая ни один аспект). "
        "Если тебе кажется, что предложение похоже на что-то из списка reserved ниже, это "
        "НЕ повод его выбросить: reserved-список — это то, что добавит код ОТДЕЛЬНО, а не "
        "признак дубликата):\n"
        + "\n".join(f"- {p.get('heading')} — {p.get('rationale')}" for p in accepted_gap_h2)
        + intent_block
        + "\n\nПострой Skeleton по правилу 5.1e (V1-V4 из rules) и формулам F1-F9. "
        f"НЕ включай в rows: {', '.join(reserved)} — эти строки добавляет код отдельно "
        "(baseline_builder.py) на ЭТОЙ странице, их дублирование в твоём ответе блокирует гейт. "
        "Запрет распространяется и на ТЕМУ, не только на буквальную формулировку: если твой "
        "собственный H2 (не из одобренного GAP-списка выше) фактически решает ту же задачу, что "
        "и один из reserved — напр. 'Сравнение X с депозитным бонусом и кешбэком' вместо "
        "reserved 'Сравнение с другими вариантами' — это тот же дубль под другой формулировкой, "
        "не включай его вовсе (2026-09-26, реальный прогон: код всё равно добавит свою секцию "
        "сравнения, и получились два почти одинаковых H2 подряд)."
        + count_line
        + "\n\ngsc_axis_ref — ОДНА ось, точное имя axis_name из списков выше, без изменений. "
        "Если несколько мелких осей по смыслу — варианты одного явления и естественно "
        "закрываются одним H2 (напр. 'на сегодня'/'действующие'/'рабочие'/'актуальные' — "
        "всё про актуальность кода), НЕ склеивай их через '/' или любой разделитель в "
        "одну строку — это не пройдёт проверку V2. Укажи только axis_name той оси, у "
        "которой impr выше остальных в этой группе; остальные не потеряются — они и так "
        "ниже порога обязательного покрытия."
        + "\n\nФИНАЛЬНАЯ ПРОВЕРКА ПЕРЕД ВЫДАЧЕЙ (тест 1.5, семантические дубли — код это НЕ "
        "проверяет, только буквальное совпадение строк, вся ответственность на тебе): пройди "
        "по ВСЕМ H2 в своём ответе попарно (оси + GAP-предложения + темы конкурентов вместе, "
        "не по отдельности) и найди пары, отвечающие на один и тот же вопрос читателя разными "
        "словами. Два типичных сигнала: (а) однокоренной глагол действия про один и тот же "
        "процесс в двух заголовках (напр. 'вывод выигрыша'/'как вывести фрибет' — оба про "
        "вывод денег, 'активировать'/'активация' про одно и то же действие); (б) оба "
        "заголовка — определение одного и того же понятия, просто разными словами ('Что такое "
        "X'/'X: что это и кому подходит' — это ОДИН и тот же вопрос 'что это', даже без общего "
        "корня-глагола; проверяй по смыслу вопроса, не только по совпадающим словам). Если "
        "нашёл такую пару — ОДИН из двух вариантов:\n"
        "  (1) слей в единственный H2 с формулировкой, явно покрывающей ВСЕ аспекты обоих "
        "(не потеряй GAP-содержание — юридический/налоговый аспект не должен пропасть, если "
        "сливаешь с практическим 'как это сделать');\n"
        "  (2) оставь оба H2, но переформулируй заголовки так, чтобы разница была ОЧЕВИДНА из "
        "самого текста заголовка, не только в уме (напр. один — 'Налог с выигрыша по фрибету "
        "БетБум: кто и сколько платит', другой — 'Как использовать фрибет БетБум: лимиты и "
        "правила отыгрыша', без слова 'вывести'/'вывод' в обоих сразу).\n"
        "Не оставляй пару как есть, если по заголовкам непонятно, какой из двух отвечает на "
        "конкретный вопрос читателя."
    )


class SkeletonBuilderClient(Protocol):
    def build_content_skeleton(
        self, *, axes: list[dict], vertex_hints: list[str], accepted_gap_h2: list[dict], target_query: str,
        rules: str, target_h2_count: tuple[int, int] | None = None, reserved_headings: list[str] | None = None,
        intent_candidates: list[dict] | None = None, competitor_headings: list[dict] | None = None,
    ) -> SkeletonBuildResult: ...


class AnthropicSkeletonBuilderClient:
    """Реальный клиент. Требует ANTHROPIC_API_KEY. Не проверен вживую (см. classifier_agent.py)."""

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium") -> None:
        import anthropic

        self._client = anthropic.Anthropic()
        self._model = model
        self._effort = effort  # "medium", не "low" — сборка Skeleton менее формульна, чем классификация

    def build_content_skeleton(
        self, *, axes: list[dict], vertex_hints: list[str], accepted_gap_h2: list[dict], target_query: str,
        rules: str, target_h2_count: tuple[int, int] | None = None, reserved_headings: list[str] | None = None,
        intent_candidates: list[dict] | None = None, competitor_headings: list[dict] | None = None,
    ) -> SkeletonBuildResult:
        user_content = build_skeleton_user_content(
            axes=axes, vertex_hints=vertex_hints, accepted_gap_h2=accepted_gap_h2, target_query=target_query,
            target_h2_count=target_h2_count, reserved_headings=reserved_headings,
            intent_candidates=intent_candidates, competitor_headings=competitor_headings,
        )

        response = self._client.messages.parse(
            model=self._model,
            max_tokens=8192,
            system=rules,
            thinking={"type": "adaptive"},  # сборка Skeleton — не чистая классификация, thinking полезен
            output_config={"effort": self._effort},
            messages=[{"role": "user", "content": user_content}],
            output_format=SkeletonBuildResult,
        )
        if response.parsed_output is None:
            raise RuntimeError(f"Модель не вернула валидный SkeletonBuildResult: stop_reason={response.stop_reason!r}")
        result = response.parsed_output
        assert isinstance(result, SkeletonBuildResult)
        return result


class HeadlessSkeletonBuilderClient:
    """
    SkeletonBuilderClient-протокол поверх `claude -p` (headless Claude Code CLI) —
    см. agents/headless_claude.py. Та же user_content-формулировка, что у
    AnthropicSkeletonBuilderClient (см. тот же комментарий в classifier_agent.py).
    """

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium") -> None:
        self._model = model
        self._effort = effort

    def build_content_skeleton(
        self, *, axes: list[dict], vertex_hints: list[str], accepted_gap_h2: list[dict], target_query: str,
        rules: str, target_h2_count: tuple[int, int] | None = None, reserved_headings: list[str] | None = None,
        intent_candidates: list[dict] | None = None, competitor_headings: list[dict] | None = None,
    ) -> SkeletonBuildResult:
        user_content = build_skeleton_user_content(
            axes=axes, vertex_hints=vertex_hints, accepted_gap_h2=accepted_gap_h2, target_query=target_query,
            target_h2_count=target_h2_count, reserved_headings=reserved_headings,
            intent_candidates=intent_candidates, competitor_headings=competitor_headings,
        )
        result = headless_claude_mod.call_structured(
            system_prompt=rules, user_content=user_content, output_model=SkeletonBuildResult,
            model=self._model, effort=self._effort,
        )
        assert isinstance(result, SkeletonBuildResult)
        return result


class OpenRouterSkeletonBuilderClient:
    """
    SkeletonBuilderClient-протокол поверх OpenRouter — тот же транспорт и та же
    ретрай-логика, что agents/block_a/classifier_agent.py:OpenRouterClassifierClient
    (используется здесь, когда headless `claude -p` недоступен из-за непринятого
    trust dialog воркспейса, а ANTHROPIC_API_KEY недействителен/не задан).
    """

    DEFAULT_MODEL = "google/gemini-3-flash-preview"
    _ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
    _MAX_ATTEMPTS = 4
    _BACKOFF_BASE_S = 2.0

    def __init__(self, model: str = DEFAULT_MODEL, api_key: str | None = None, timeout_s: float = 60.0) -> None:
        import os

        self._model = model
        self._api_key = api_key or os.environ.get("OPENROUTER_API_KEY")
        if not self._api_key:
            raise RuntimeError("OPENROUTER_API_KEY не найден ни в аргументе, ни в окружении")
        self._timeout_s = timeout_s

    def _parse(self, *, system: str, user_content: str) -> SkeletonBuildResult:
        import json
        import time

        import requests

        body = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "SkeletonBuildResult", "strict": True,
                    "schema": SkeletonBuildResult.model_json_schema(),
                },
            },
        }
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}

        last_exc: Exception | None = None
        for attempt in range(self._MAX_ATTEMPTS):
            try:
                response = requests.post(self._ENDPOINT, headers=headers, json=body, timeout=self._timeout_s)
                if response.status_code == 429 or 500 <= response.status_code < 600:
                    raise requests.exceptions.HTTPError(
                        f"OpenRouter {response.status_code}: {response.text[:500]}", response=response
                    )
                response.raise_for_status()
                content = response.json()["choices"][0]["message"]["content"]
                return SkeletonBuildResult.model_validate(json.loads(model_transport.strip_json_fence(content)))
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout,
                    requests.exceptions.HTTPError, requests.exceptions.ChunkedEncodingError) as exc:
                last_exc = exc
                if attempt == self._MAX_ATTEMPTS - 1:
                    break
                time.sleep(self._BACKOFF_BASE_S * (2 ** attempt))
        raise RuntimeError(f"OpenRouter не ответил после {self._MAX_ATTEMPTS} попыток: {last_exc}") from last_exc

    def build_content_skeleton(
        self, *, axes: list[dict], vertex_hints: list[str], accepted_gap_h2: list[dict], target_query: str,
        rules: str, target_h2_count: tuple[int, int] | None = None, reserved_headings: list[str] | None = None,
        intent_candidates: list[dict] | None = None, competitor_headings: list[dict] | None = None,
    ) -> SkeletonBuildResult:
        user_content = build_skeleton_user_content(
            axes=axes, vertex_hints=vertex_hints, accepted_gap_h2=accepted_gap_h2, target_query=target_query,
            target_h2_count=target_h2_count, reserved_headings=reserved_headings,
            intent_candidates=intent_candidates, competitor_headings=competitor_headings,
        )
        return self._parse(system=rules, user_content=user_content)


class StubSkeletonBuilderClient:
    """Детерминированный клиент для тестов — тот же паттерн, что StubClassifierClient."""

    def __init__(self, result: SkeletonBuildResult | None = None) -> None:
        self.result = result or SkeletonBuildResult(rows=[])
        self.calls: int = 0
        self.last_kwargs: dict = {}  # последний набор аргументов вызова — для проверок в тестах

    def build_content_skeleton(
        self, *, axes: list[dict], vertex_hints: list[str], accepted_gap_h2: list[dict], target_query: str,
        rules: str, target_h2_count: tuple[int, int] | None = None, reserved_headings: list[str] | None = None,
        intent_candidates: list[dict] | None = None, competitor_headings: list[dict] | None = None,
    ) -> SkeletonBuildResult:
        self.calls += 1
        self.last_kwargs = {
            "axes": axes, "vertex_hints": vertex_hints, "accepted_gap_h2": accepted_gap_h2,
            "target_query": target_query, "target_h2_count": target_h2_count, "reserved_headings": reserved_headings,
            "intent_candidates": intent_candidates, "competitor_headings": competitor_headings,
        }
        return self.result
