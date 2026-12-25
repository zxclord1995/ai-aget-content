"""
LLM-агент Блока B — второй, отдельный вызов ПОСЛЕ skeleton_builder_agent.py.
skeleton_builder решает СТРУКТУРУ (какие H2, в каком порядке, по какой формуле);
этот агент, видя уже готовый Skeleton целиком + весь пул фактов (A.5 PFS) +
все FAQ-кандидаты сразу, решает СОДЕРЖАНИЕ каждой строки — короткий бриф и
назначенное подмножество фактов, — чтобы passage_writer_agent.py (Block C),
который пишет каждый пассаж ИЗОЛИРОВАННО и не видит соседей, не изобретал
одно и то же в разных H2/FAQ независимо друг от друга.

Обнаружено по реальному прогону: 8 из 10 FAQ-вопросов, сгенерированных без
этого шага, отвечали практически одно и то же (шаги регистрации) — потому что
каждый вызов passage_writer выбирал общий пул key_facts/vertex_hints вслепую,
без разметки "кому что". Здесь же FAQ-кандидаты (часто near-duplicate GSC-хвосты)
дополнительно схлопываются по смыслу в meньшее число вопросов.

НЕ переоткрывает структуру: не может добавить/убрать/переименовать H2 — только
приписать content_brief/must_use_facts к уже существующим заголовкам по имени.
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

# opus-5 -> haiku-4.5 -> sonnet-5 (2026-09-17): изначальная гипотеза тиринга —
# схлопывание near-duplicate вопросов выглядело как самая дешёвая задача файла,
# haiku-4.5 казался достаточным. Реальный прогон (полный ре-прогон
# /bukmekerskye-kontory/) опроверг это: haiku успешно отработал 2 ревизии
# подряд (раздача ~20 фактов по 13-17 H2 без дублей + дедуп ~20 FAQ-кандидатов
# в один вызов — на деле не тривиальная задача, объём контекста растёт с
# каждой ревизией skeleton), а на 3-й завис на 180с x 3 попытки без ответа и
# уронил весь процесс необработанным исключением (это до гейтов — ретрай-логика
# не успевает сработать, когда сам вызов модели не возвращается). Риск (упавший
# многочасовой прогон) не стоит экономии на одном вызове за ревизию блока —
# вернули sonnet-5, тот же уровень, что у skeleton_builder_agent.py.
DEFAULT_MODEL = "claude-sonnet-5"


# 2026-09-30, по прямому запросу оператора (та же правка, что 2026-09-28 у
# passage_writer_agent.py) — роль+пример только здесь, не в rules/block_b_rules.md:
# файл общий со skeleton_builder_agent.py (первый вызов, строит структуру),
# роль "шеф-редактор" ему не подходит — он не редактирует содержание, а решает,
# какие вообще нужны H2.
_ROLE_PREAMBLE = """# Роль

Ты — шеф-редактор, специализируешься на беттинге. Получаешь уже готовую структуру страницы (Skeleton, построена другим агентом, заголовки менять нельзя) и весь пул проверенных фактов разом — твоя работа развести содержание по разделам так, чтобы они не отвечали на один и тот же вопрос читателя разными словами, и ни один факт с числом не повторялся без необходимости в нескольких местах.

# Пример 1 — content_brief и разведение тем

Хорошо: H2 «Что такое промокод» -> content_brief «Базовое определение и виды бонусов в нише, без сумм и без процедуры получения — это в других H2». H2 «Как активировать промокод» -> content_brief «Пошаговая процедура: форма регистрации, поле ввода кода, идентификация». Почему хорошо: разные ракурсы, факты не пересекаются — по одному content_brief видно, о чём именно каждый раздел, не перепутать.

Плохо: оба H2 получают content_brief вида «Объясняет промокод и как им пользоваться». Почему плохо: одинаковая формулировка для разных заголовков — оба раздела на практике напишут одно и то же, несмотря на разные H2 (тест на дубликат, правило 1.5).

# Пример 2 — key_theses и constraints (2026-09-30, по прямому запросу оператора:
реальный прогон показал, что одного content_brief мало — изолированный писатель
всё равно влезает в тему соседнего H2, если граница не названа явно и отдельно
от общей цели раздела)

Хорошо: H2 «Что такое промокод БК Пример» -> key_theses: ["код сам не создаёт бонус, только привязывает счёт к акции", "форматов бонусов в нише шесть: фрибет/депозитный/кешбэк/страховка/бустер/купон"]; constraints: ["не суммы и лимиты фрибета — это в H2 'Промокод на фрибет: суммы и условия'", "не процедура ввода кода — это в H2 'Как активировать промокод'"]. Почему хорошо: тезисы — конкретные утверждения, не пересказ content_brief; ограничения называют КОНКРЕТНЫЙ H2-владельца темы, а не абстрактное "не повторяйся".

Плохо: key_theses: ["рассказать про промокод и как он работает"] (это пересказ заголовка, не тезис — ничего конкретного, что должно попасть в текст); constraints: ["не быть слишком длинным"] (это не ограничение по теме, а требование к объёму — не то поле).

---

"""


# rules/block_b_rules.md общий со skeleton_builder_agent.py — этот агент
# структуру НЕ строит и НЕ меняет (см. докстринг модуля), поэтому секции про
# заземление на конкурентов, классы осей, формулы F1-F9, зарезервированные
# baseline-заголовки, Matrix Validation V1-V4 и тест на семантические дубли —
# все они решения skeleton_builder'а, не его. "8 fan-out осей" оставлена — она
# нужна ЕМУ ЖЕ для правила 2.5 (сверить ось FAQ-кандидата с осями уже
# назначенных content-H2, gsc_axis_ref).
_EXCLUDED_RULE_HEADER_RE = re.compile(
    r"^## (Вход\b|A\.6 CSM|Класс оси|Формулы пассажей|Правила 5\.1d|"
    r"Правило 5\.1e|Тест на дубли|Формат вывода)"
)


def _filter_rules_for_outline_builder(full_rules_md: str) -> str:
    sections = re.split(r"(?m)(?=^## )", full_rules_md)
    kept = [s for s in sections[1:] if not _EXCLUDED_RULE_HEADER_RE.match(s)]
    return "# Правила Блока B для раздачи содержания — срез под эту роль\n\n" + "".join(kept).strip() + "\n"


def load_rules_slice() -> str:
    return _ROLE_PREAMBLE + _filter_rules_for_outline_builder(_RULES_PATH.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Структурированный формат ответа
# ---------------------------------------------------------------------------


class OutlineRowBrief(BaseModel):
    model_config = {"extra": "forbid"}

    heading: str = Field(..., description="Точное совпадение с heading уже существующей строки Skeleton")
    content_brief: str = Field(
        ..., description="1-3 предложения: о чём именно этот H2, чем отличается от остальных H2/FAQ страницы"
    )
    key_theses: list[str] = Field(
        default_factory=list,
        description="2-4 КОРОТКИХ тезиса (не длиннее 12 слов каждый), которые обязаны попасть в текст — "
        "конкретные утверждения, не пересказ content_brief другими словами",
    )
    constraints: list[str] = Field(
        default_factory=list,
        description="0-3 КОРОТКИХ пункта: что именно НЕ раскрывать здесь, потому что это закреплено за "
        "другим конкретным H2 (назови его) — не общее 'не повторяйся'",
    )
    must_use_facts: list[str] = Field(
        default_factory=list,
        description="Подмножество key_facts, назначенное ИМЕННО этому H2 — не дублировать в других строках, "
        "если факт не требуется по смыслу в двух местах одновременно",
    )


class FaqOutlineEntry(BaseModel):
    model_config = {"extra": "forbid"}

    question: str = Field(..., description="Итоговый FAQ-вопрос — может объединять несколько похожих кандидатов")
    content_brief: str = Field(..., description="Коротко: что в ответе, чем отличается от других FAQ и от content-H2")
    must_use_facts: list[str] = Field(default_factory=list)


class OutlineResult(BaseModel):
    model_config = {"extra": "forbid"}

    row_briefs: list[OutlineRowBrief]
    faq_outline: list[FaqOutlineEntry] = Field(
        default_factory=list, description="Курированный FAQ-план — обычно КОРОЧЕ списка faq_candidate_questions"
    )
    table_headings: list[str] = Field(
        default_factory=list,
        description=(
            "Точные heading уже существующих content-H2 (без FAQ/baseline), которые должны "
            "выйти в формате сравнительной таблицы — не больше max_additional_tables штук. "
            "Раньше формат comparison_table решался эвристикой по ключевым словам заголовка на "
            "Block C (agents/block_c/passage_context.decide_passage_format) без общего бюджета "
            "на страницу и без проверки, что таблица реально появится — теперь решение здесь, "
            "разом по всему Skeleton, с явным лимитом."
        ),
    )


# ---------------------------------------------------------------------------
# Клиент — протокол + реальная реализация + stub
# ---------------------------------------------------------------------------


class OutlineBuilderClient(Protocol):
    def build_outline(
        self,
        *,
        skeleton_headings: list[dict],
        key_facts: list[str],
        faq_candidate_questions: list[str],
        rules: str,
        max_additional_tables: int = 5,
    ) -> OutlineResult: ...


def _user_content(
    *, skeleton_headings: list[dict], key_facts: list[str], faq_candidate_questions: list[str],
    max_additional_tables: int = 5,
) -> str:
    tables_instruction = (
        f"\n\nВыбери table_headings — от 0 до {max_additional_tables} заголовков ИЗ Skeleton выше "
        "(точное совпадение heading), которые реально выиграют от сравнительной таблицы "
        "(несколько сопоставимых объектов/условий/чисел бок о бок), а не просто содержат слово "
        "\"сравнение\". Не выбирай заголовок, если данных для >=2 строк x >=2 столбцов по факту "
        "нет — пустая или однострочная таблица хуже прозы. Не выбирай H2 подряд по одной и той же "
        "оси сравнения (два разных H2 с таблицей брендов — плохо, один таблицей, другой текстом — "
        "хорошо)."
        if max_additional_tables > 0
        else "\n\nБюджет таблиц на странице исчерпан обязательными секциями — верни table_headings "
        "пустым списком."
    )
    return (
        "Ниже — уже готовый Skeleton страницы (заголовки НЕ менять, не добавлять и не убирать) "
        "и весь пул проверенных фактов. Твоя задача — раздать факты по H2 и написать короткий "
        "бриф под каждый, чтобы разные H2/FAQ не отвечали одно и то же.\n\n"
        "Skeleton (heading — gsc_axis_ref — formula):\n"
        + "\n".join(
            f"- {h['heading']!r} — {h.get('gsc_axis_ref')!r} — {h.get('formula')!r}" for h in skeleton_headings
        )
        + "\n\nВесь пул проверенных фактов (A.5 PFS):\n"
        + "\n".join(f"- {f}" for f in key_facts)
        + "\n\nКандидаты FAQ-вопросов (часто near-duplicate GSC/PAA-хвосты, одна и та же "
        "потребность разными словами):\n"
        + "\n".join(f"- {q}" for q in faq_candidate_questions)
        + "\n\nДля каждого H2, кроме content_brief, заполни ещё два поля (2026-09-30, "
        "по прямому запросу оператора — одного content_brief оказалось мало, изолированный "
        "писатель Block C реальный раз влез в тему соседнего раздела несмотря на оговорку "
        "внутри content_brief):\n"
        "- key_theses: 2-4 КОРОТКИХ конкретных тезиса (не длиннее ~12 слов каждый), которые "
        "обязаны попасть в текст — утверждения, не пересказ content_brief другими словами. "
        "Если у темы раздела есть однородный перечень (виды/форматы/каналы, 3+ штук) — оформи "
        "его как тезисы-пункты, а не одним длинным тезисом через запятую.\n"
        "- constraints: 0-3 КОРОТКИХ пункта — что именно НЕ раскрывать здесь, потому что это "
        "закреплено за ДРУГИМ конкретным H2 (назови его точный heading). Не общее 'не повторяйся' "
        "— конкретная тема + конкретный владелец.\n\n"
        "Для каждого H2 из Skeleton: content_brief (1-3 предложения, чем ИМЕННО этот H2 "
        "отличается от соседних — не пересказ заголовка) и must_use_facts (подмножество списка "
        "фактов выше). КАЖДЫЙ конкретный факт с числом (сумма/срок/коэффициент/лимит, привязанные "
        "к конкретному бренду — напр. 'Fonbet даёт 15000 ₽') — в must_use_facts РОВНО ОДНОГО H2 на "
        "всю страницу, без исключений: даже если факт кажется в равной мере уместным для нескольких "
        "H2, выбери ОДИН, где он раскрывается полностью с числом, для остальных — общая формулировка "
        "без этого числа (2026-09-26, по прямому запросу оператора — реальный прогон показал один и "
        "тот же факт с числом в 3-5 разных H2 подряд, это читается как заезженная пластинка, не как "
        "покрытие темы). Единственное исключение — секция роли product_comparison/pros_cons: там "
        "число обязано повториться в таблице, даже если уже раскрыто прозой в другом H2. "
        "Для FAQ (правило 2.5 — 'FAQ как недостающие кластеры'): схлопни near-duplicate вопросы "
        "в меньшее число, но ГЛАВНОЕ — для каждого оставшегося кандидата сверь его тему/ось с "
        "gsc_axis_ref и заголовками content-H2 выше. Если тот же факт/механика уже раскрыт в "
        "каком-то H2 — либо выбрось этот FAQ-вопрос совсем, либо перепиши его content_brief на "
        "КРАЕВОЙ случай/исключение из этой же темы, которого в H2 нет (не тот же факт короче — "
        "другой вопрос). Плохо: H2 говорит 'фрибет отыгрывается коэффициентом от 1.5 за 30 дней', "
        "FAQ пересказывает то же самое другими словами — это тот же кластер, не новый. Хорошо: "
        "FAQ про то, чего H2 не покрывает — 'можно ли отыграть на экспрессе', 'что если коэффициент "
        "упал после ставки', 'можно ли разделить фрибет на несколько ставок'. Каждому оставшемуся "
        "вопросу — свой content_brief с фактами, которых нет в must_use_facts соседних H2.\n\n"
        "ВАЖНО: слово 'H2' и любые технические ссылки на структуру документа (номер раздела, "
        "'из списка выше' и т.п.) — это только для твоего внутреннего анализа при сверке тем. "
        "В сам question (текст FAQ-вопроса, который увидит читатель) они попадать не должны ни "
        "в каком виде — вопрос обязан звучать как обычный человеческий вопрос без технического "
        "жаргона (2026-09-26, реальный прогон: вопрос получился 'если БК не входит в список из "
        "H2 8' — утёкшая внутренняя метка вместо естественной формулировки).\n\n"
        "Кандидаты с меткой '[ДИФФЕРЕНЦИАТОР — ...]' в начале — это темы от отдельного GAP-анализа "
        "(semantic_gap_agent): их нет ни у конкурентов, ни в нашем Skeleton, за ними нет "
        "подтверждённого поискового спроса (не из GSC/PAA). Именно поэтому content_brief для них "
        "должен явно требовать короткий ответ (300-500 символов) СТРОГО про указанный узкий угол — "
        "не разворачивать в общую механику темы и не превращать в полноценный H2 по объёму."
        + tables_instruction
    )


class AnthropicOutlineBuilderClient:
    """Реальный клиент. Требует ANTHROPIC_API_KEY. Не проверен вживую (см. classifier_agent.py)."""

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium") -> None:
        import anthropic

        self._client = anthropic.Anthropic()
        self._model = model
        self._effort = effort

    def build_outline(
        self,
        *,
        skeleton_headings: list[dict],
        key_facts: list[str],
        faq_candidate_questions: list[str],
        rules: str,
        max_additional_tables: int = 5,
    ) -> OutlineResult:
        user_content = _user_content(
            skeleton_headings=skeleton_headings, key_facts=key_facts,
            faq_candidate_questions=faq_candidate_questions,
            max_additional_tables=max_additional_tables,
        )
        response = self._client.messages.parse(
            model=self._model,
            max_tokens=8192,
            system=rules,
            thinking={"type": "adaptive"},
            output_config={"effort": self._effort},
            messages=[{"role": "user", "content": user_content}],
            output_format=OutlineResult,
        )
        if response.parsed_output is None:
            raise RuntimeError(f"Модель не вернула валидный OutlineResult: stop_reason={response.stop_reason!r}")
        result = response.parsed_output
        assert isinstance(result, OutlineResult)
        return result


class HeadlessOutlineBuilderClient:
    """
    OutlineBuilderClient-протокол поверх `claude -p` (headless Claude Code CLI) —
    см. agents/headless_claude.py.
    """

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "medium") -> None:
        self._model = model
        self._effort = effort

    def build_outline(
        self,
        *,
        skeleton_headings: list[dict],
        key_facts: list[str],
        faq_candidate_questions: list[str],
        rules: str,
        max_additional_tables: int = 5,
    ) -> OutlineResult:
        user_content = _user_content(
            skeleton_headings=skeleton_headings, key_facts=key_facts,
            faq_candidate_questions=faq_candidate_questions,
            max_additional_tables=max_additional_tables,
        )
        result = headless_claude_mod.call_structured(
            system_prompt=rules, user_content=user_content, output_model=OutlineResult,
            model=self._model, effort=self._effort,
        )
        assert isinstance(result, OutlineResult)
        return result


class OpenRouterOutlineBuilderClient:
    """OutlineBuilderClient-протокол поверх OpenRouter — тот же паттерн, что
    skeleton_builder_agent.py:OpenRouterSkeletonBuilderClient."""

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

    def build_outline(
        self,
        *,
        skeleton_headings: list[dict],
        key_facts: list[str],
        faq_candidate_questions: list[str],
        rules: str,
        max_additional_tables: int = 5,
    ) -> OutlineResult:
        import json
        import time

        import requests

        user_content = _user_content(
            skeleton_headings=skeleton_headings, key_facts=key_facts,
            faq_candidate_questions=faq_candidate_questions,
            max_additional_tables=max_additional_tables,
        )
        body = {
            "model": self._model,
            "messages": [{"role": "system", "content": rules}, {"role": "user", "content": user_content}],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "OutlineResult", "strict": True, "schema": OutlineResult.model_json_schema()},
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
                return OutlineResult.model_validate(json.loads(model_transport.strip_json_fence(content)))
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout,
                    requests.exceptions.HTTPError, requests.exceptions.ChunkedEncodingError) as exc:
                last_exc = exc
                if attempt == self._MAX_ATTEMPTS - 1:
                    break
                time.sleep(self._BACKOFF_BASE_S * (2 ** attempt))
        raise RuntimeError(f"OpenRouter не ответил после {self._MAX_ATTEMPTS} попыток: {last_exc}") from last_exc


class StubOutlineBuilderClient:
    """Детерминированный клиент для тестов — тот же паттерн, что StubSkeletonBuilderClient."""

    def __init__(self, result: OutlineResult | None = None) -> None:
        self.result = result or OutlineResult(row_briefs=[], faq_outline=[])
        self.calls: int = 0
        self.last_kwargs: dict = {}  # последний набор аргументов вызова — для проверок в тестах

    def build_outline(self, **kwargs) -> OutlineResult:
        self.calls += 1
        self.last_kwargs = kwargs
        return self.result
