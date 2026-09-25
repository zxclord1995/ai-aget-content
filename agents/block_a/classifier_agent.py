"""
LLM-агент Блока A. Единственное место в этом блоке, где реально вызывается модель —
все остальные модули пакета (collector_*, vertex_extractor, predicate_extractor,
bold_family_builder) чистый код (ТЗ 2.5: счётное/сравнимое — код, семантика — LLM).

3 задачи, требующие семантического суждения (не сводятся к сравнению/счёту):
  1. classify_axes    — группировка GSC-хвостов в оси (1.4c/1.4d): нужно понять,
                          что "для старых игроков" и "для зарегистрированных" —
                          одна и та же ось, а "на пополнение" — другая.
  2. classify_headings — SEMANTIC/STRUCTURAL классификация H2/H3 конкурентов (1.4f)
                          и маппинг на наши оси.
  3. detect_gaps       — GAP detection (1.5): открытый анализ, не таксономия — нужно
                          прочитать сниппеты топ-10 и предложить 2 H2 + 1 факт, которых
                          нет ни у кого в топе; человек валидирует каждое предложение
                          вручную (status), гейт E->publish ждёт этого решения.

Матрица 1.4h (7 классов по impr% x coverage) сюда НЕ входит — это чистая числовая
lookup-таблица (см. rules/block_a_rules.md), место ей в orchestrator/gates.py или
отдельном axis_matrix.py, не в LLM-агенте (ТЗ 2.5).

Контракт агента (ТЗ раздел 5):
  INPUT:  строго типизированные данные + срез rules/block_a_rules.md (не весь промпт)
  OUTPUT: Pydantic-модель через client.messages.parse() (structured output),
          валидируется библиотекой ДО того, как метод вернёт результат
  SYSTEM PROMPT: только rules/block_a_rules.md
  TEMPERATURE: в ТЗ указана "низкая (0-0.3)", но текущие модели (claude-opus-5 и
    новее) отклоняют temperature/top_p/top_k параметры (400 invalid_request_error —
    см. справочник claude-api). Замена — output_config.effort="low" плюс
    thinking отключён (эти 3 задачи не require глубокого рассуждения, это
    классификация по явному словарю правил, не открытое исследование).
  NO SHARED CONTEXT — каждый вызов независим, без истории чата

ЧЕСТНАЯ ОГОВОРКА: в этой среде нет ANTHROPIC_API_KEY, вызовов к живому API не
было. AnthropicClassifierClient написан по документации anthropic==0.120.2
(structured output через .parse(), effort вместо temperature), но не прогнан
ни разу. Перед использованием — прогнать один реальный запрос и свериться
с реальной формой response.parsed_output.

OpenRouterClassifierClient — рекомендуемый рабочий transport по умолчанию (см. его
докстринг): прогнан вживую на реальном OPENROUTER_API_KEY, включая вложенную схему
GapProposalBatch. classify_headings отдельно не тестирован (то же по форме, что
проверенные classify_axes/detect_gaps — риск низкий, но честно не прогнан).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from agents import headless_claude as headless_claude_mod
from agents import model_transport

_RULES_PATH = Path(__file__).resolve().parent.parent.parent / "rules" / "block_a_rules.md"

DEFAULT_MODEL = "claude-opus-5"  # 2026-09-26: прямой запрос оператора — блок A ключевой по
# важности, всегда opus для Anthropic/Headless-клиентов, невзирая на прежний тиринг-аргумент
# (задачи файла формально сводятся к классификации по словарю правил, но оператор хочет
# максимальное качество суждения здесь). OpenRouterClassifierClient ниже НЕ затронут — на
# OpenRouter нет проверенного id для Opus в этом кодбейзе, дефолт остаётся gemini-3-flash-preview.


def load_rules_slice() -> str:
    """Единственный текст правил, который видит LLM — не весь мастер-промпт (ТЗ 9)."""
    return _RULES_PATH.read_text(encoding="utf-8")


def _magnitude_block(bold_terms: "list[str] | None") -> str:
    """
    П2 SPEC-перестройка legalbet-text — расширение classify_axes() одним и тем
    же вызовом (2.1 плана внедрения legalbet-skill), не отдельным LLM-шагом:
    модель уже читает и оси, и bold-фрагменты в одном контексте страницы.
    Идентичный текст переиспользуется во всех 3 реальных клиентах ниже (тот же
    принцип дублирования user_content, что уже в этом файле — см. докстринг
    HeadlessClassifierClient).
    """
    if not bold_terms:
        return ""
    return (
        "\n\nОтдельно классифицируй bold-фрагменты SERP ниже (харвест подсветок, "
        "П2) по одной из 5 магнитуд — factы/freshness/action/intent/tech_link:\n"
        "  fact — жёсткие утверждения, параметры, суммы, сроки, правила;\n"
        "  freshness — сигнал актуальности ('на сегодня', 'действующий');\n"
        "  action — инструкции, шаги (зарегистрироваться, ввести код);\n"
        "  intent — разведение пользовательских сценариев (новые vs старые);\n"
        "  tech_link — механика продукта (как считается, почему не работает).\n"
        "Для каждого фрагмента верни term (буквально как во входе), magnitude и "
        "короткую target_section_hint (в каком блоке странице уместно). Если "
        "фрагмент — мусор/навигация, не пиши для него запись вообще, не выдумывай "
        "магнитуду через силу.\n\nBold-фрагменты:\n" + "\n".join(f"- {t}" for t in bold_terms)
    )


# ---------------------------------------------------------------------------
# Структурированные форматы ответа (Pydantic output_format для .parse())
# ---------------------------------------------------------------------------


class AxisGroupingResult(BaseModel):
    """Правило 1.4c/1.4d: одна семантическая ось, найденная среди хвостов."""

    model_config = {"extra": "forbid"}

    axis_name: str = Field(..., description="Короткое название оси, напр. 'без депозита'")
    axis_keywords: list[str] = Field(
        ...,
        description="1-2 самых частотных осевых слова, отличающих хвост от вершины. "
        "Каждый элемент — ОДНО слово (напр. 'сегодня'), не словосочетание ('на "
        "сегодня') и не исчерпывающий список синонимов — все элементы списка "
        "проверяются как обязательный набор, встречающийся вместе в одном "
        "предложении. Синонимичные хвосты — в matched_queries, не сюда.",
    )
    matched_queries: list[str] = Field(..., description="Запросы из входа, отнесённые к этой оси")
    is_hidden_core_split: bool = Field(
        False, description="True, если ось найдена вторым проходом 1.4d (была скрыта в CORE)"
    )


class HighlightMagnitude(BaseModel):
    """
    П2 SPEC-перестройка legalbet-text: классификация bold-фрагмента по одной из
    5 магнитуд — определяет, в каком блоке страницы термин должен стоять
    (agents/block_c/pipeline.py::_planned_triplet_hints_from_block_a решает то
    же для предикатной карты, эта магнитуда — для харвеста подсветок отдельно).
    """

    model_config = {"extra": "forbid"}

    term: str = Field(..., description="Bold-фрагмент из входного списка, буквально")
    magnitude: str = Field(
        ..., description="Один из: fact | freshness | action | intent | tech_link (П2 SPEC)"
    )
    target_section_hint: str = Field(
        ..., description="Короткая подсказка, в каком блоке страницы это уместно (не заголовок дословно)"
    )


class AxisGroupingBatch(BaseModel):
    model_config = {"extra": "forbid"}

    axes: list[AxisGroupingResult]
    unassigned_queries: list[str] = Field(
        default_factory=list, description="Запросы, оставшиеся в CORE без явной оси"
    )
    highlight_magnitudes: list[HighlightMagnitude] = Field(
        default_factory=list,
        description="Магнитуды bold-фрагментов из bold_terms — пусто, если bold_terms не передан",
    )


class HeadingClassification(BaseModel):
    model_config = {"extra": "forbid"}

    heading_text: str
    heading_class: str = Field(..., description="'SEMANTIC' или 'STRUCTURAL' (правило 1.4f)")
    mapped_axis: str | None = Field(None, description="Название нашей оси, если heading_class=SEMANTIC")


class HeadingClassificationBatch(BaseModel):
    model_config = {"extra": "forbid"}

    classifications: list[HeadingClassification]


class GapH2Proposal(BaseModel):
    model_config = {"extra": "forbid"}

    heading: str = Field(..., description="H2, не раскрытый ни на одной странице топ-10")
    rationale: str = Field(..., description="Почему это релевантно вершине и не тривиально")
    evidence: str = Field(..., description="Сколько страниц топа проверено, что тема не раскрыта")


class GapFactProposal(BaseModel):
    model_config = {"extra": "forbid"}

    fact: str = Field(..., description="Конкретный факт/цифра/расчёт, которого нет ни у одного конкурента")
    rationale: str
    evidence: str


class GapProposalBatch(BaseModel):
    model_config = {"extra": "forbid"}

    h2_proposals: list[GapH2Proposal] = Field(..., min_length=2, max_length=2)
    fact_proposal: GapFactProposal


class ConsensusTopicProposal(BaseModel):
    model_config = {"extra": "forbid"}

    heading: str = Field(..., description="H2 по теме, которую покрывает большинство источников")
    rationale: str = Field(..., description="Чем эта тема отличается от уже покрытых, почему заслуживает H2")
    coverage_count: int = Field(..., description="Сколько источников (из переданных) реально раскрывают эту тему")
    evidence: str = Field(..., description="Какие источники (по именам) и как именно её раскрывают")


class ConsensusTopicBatch(BaseModel):
    model_config = {"extra": "forbid"}

    proposals: list[ConsensusTopicProposal] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Клиент — протокол + реальная реализация (Anthropic) + stub для тестов
# ---------------------------------------------------------------------------


class ClassifierClient(Protocol):
    def classify_axes(
        self, *, target_query: str, tail_queries: list[str], rules: str,
        bold_terms: list[str] | None = None,
    ) -> AxisGroupingBatch: ...

    def classify_headings(
        self, *, headings: list[str], axes: list[str], rules: str
    ) -> HeadingClassificationBatch: ...

    def detect_gaps(
        self, *, target_query: str, competitor_snippets: list[str], rules: str
    ) -> GapProposalBatch: ...

    def detect_consensus_topics(
        self,
        *,
        target_query: str,
        competitor_headings_by_source: dict[str, list[str]],
        already_covered_headings: list[str],
        min_coverage: int,
        rules: str,
    ) -> ConsensusTopicBatch:
        """Инверсия detect_gaps (правило 1.5 по духу, не по букве): ищет темы, которые
        раскрывает БОЛЬШИНСТВО источников (>= min_coverage), но которых нет среди
        already_covered_headings — независимо от того, есть ли под эту тему GSC-спрос.
        Нужен для hub/каталожных страниц, где skeleton строится по GSC-осям
        (agents/block_a/axis_matrix.py) и реальный, но малообъёмный или отсутствующий
        в GSC интент иначе не пройдёт дальше NICHE_DIFFERENTIATOR (лимит 0-2 в V4,
        agents/block_b/skeleton_validator.py) или не станет осью вовсе."""
        ...


class AnthropicClassifierClient:
    """Реальный клиент. Требует ANTHROPIC_API_KEY (или `ant auth login`) в окружении."""

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "low") -> None:
        import anthropic  # локальный импорт: не тянуть SDK туда, где используется только stub

        self._client = anthropic.Anthropic()
        self._model = model
        self._effort = effort

    def _parse(self, *, system: str, user_content: str, output_format: type[BaseModel]) -> BaseModel:
        response = self._client.messages.parse(
            model=self._model,
            max_tokens=4096,
            system=system,
            # thinking отключён: effort<=high, задача — классификация по явному
            # словарю правил, не открытое рассуждение (см. докстринг модуля).
            thinking={"type": "disabled"},
            output_config={"effort": self._effort},
            messages=[{"role": "user", "content": user_content}],
            output_format=output_format,
        )
        if response.parsed_output is None:
            raise RuntimeError(
                f"Модель не вернула валидный {output_format.__name__}: stop_reason={response.stop_reason!r}"
            )
        return response.parsed_output

    def classify_axes(
        self, *, target_query: str, tail_queries: list[str], rules: str,
        bold_terms: list[str] | None = None,
    ) -> AxisGroupingBatch:
        user_content = (
            f"Главный запрос страницы: {target_query!r}.\n"
            "Сгруппируй хвосты по правилу 1.4c/1.4d в семантические оси. "
            "Помни про второй проход (1.4d): опечатки бренда и синонимы термина НЕ "
            "выносить в отдельную ось, суммировать в CORE. Это касается и обычной "
            "кластеризации 1.4c в целом: если несколько модификаторов-хвостов "
            "означают по сути одно и то же (напр. 'на сегодня'/'действующие'/"
            "'рабочие'/'актуальные' — все про 'сейчас валиден') — это ОДНА ось "
            "с суммарным impr, не 3-4 отдельные почти повторяющие друг друга оси: "
            "дробление на много мелких синонимичных осей потом не проходит V4 "
            "(лимит на число KEEP_CONVERSION/NICHE H2 в Skeleton).\n\n"
            "axis_keywords — 1-2 САМЫХ частотных отдельных слова оси (не словосочетания "
            "и не фразы: 'сегодня', НЕ 'на сегодня'). Это НЕ список всех синонимов — "
            "дальше по коду все слова из axis_keywords проверяются как обязательный "
            "набор, встречающийся вместе в одном предложении, поэтому длинный список "
            "почти никогда не наберёт покрытие. Если у оси несколько синонимичных "
            "хвостов ('на сегодня'/'действующие'/'рабочие'/'актуальные' — про одно и "
            "то же), сложи их impr в ОДНУ ось (axis_name вроде 'актуальность') и "
            "перечисли синонимы в matched_queries, а axis_keywords оставь коротким — "
            "1-2 словами, которые реалистично стоят рядом в одном предложении.\n\n"
            "Хвосты:\n"
            + "\n".join(f"- {q}" for q in tail_queries)
            + _magnitude_block(bold_terms)
        )
        result = self._parse(system=rules, user_content=user_content, output_format=AxisGroupingBatch)
        assert isinstance(result, AxisGroupingBatch)
        return result

    def classify_headings(
        self, *, headings: list[str], axes: list[str], rules: str
    ) -> HeadingClassificationBatch:
        user_content = (
            "Классифицируй каждый заголовок конкурента как SEMANTIC или STRUCTURAL "
            "по правилу 1.4f (STRUCTURAL = Методология/Ответственная игра/FAQ/О компании/"
            "Автор/Источники; всё остальное содержательное — SEMANTIC). Если SEMANTIC — "
            "укажи ближайшую из наших осей.\n\n"
            f"Наши оси: {', '.join(axes)}\n\nЗаголовки конкурента:\n"
            + "\n".join(f"- {h}" for h in headings)
        )
        result = self._parse(system=rules, user_content=user_content, output_format=HeadingClassificationBatch)
        assert isinstance(result, HeadingClassificationBatch)
        return result

    def detect_gaps(
        self, *, target_query: str, competitor_snippets: list[str], rules: str
    ) -> GapProposalBatch:
        user_content = (
            f"Главный запрос: {target_query!r}. Прочитай сниппеты топ-10 ниже как читатель, "
            "не как чек-лист по категориям, и найди реальный пробел — то, чего систематически "
            "нет ни у одной из этих конкретных страниц.\n\n"
            "Предложи РОВНО 2 H2-заголовка на темы, не раскрытые ни у одного конкурента, и "
            "РОВНО 1 факт (цифра/расчёт/утверждение), которого нет ни у кого в топе. Не "
            "подгоняй находки под заранее заданные категории — если честный факт не находится, "
            "явно отрази это в evidence, не выдумывай цифру.\n\n"
            "Сниппеты топ-10:\n\n" + "\n\n---\n\n".join(competitor_snippets)
        )
        result = self._parse(system=rules, user_content=user_content, output_format=GapProposalBatch)
        assert isinstance(result, GapProposalBatch)
        return result


class HeadlessClassifierClient:
    """
    Тот же ClassifierClient-протокол, но транспорт — `claude -p` (headless Claude
    Code CLI) вместо anthropic.Anthropic(). Аутентификация — через подписку
    пользователя (сессия CLI), не ANTHROPIC_API_KEY. См. agents/headless_claude.py
    про механику (--json-schema, --system-prompt, --no-session-persistence).
    User-content строки — буквально те же формулировки, что в AnthropicClassifierClient,
    намеренно не вынесены в общий метод: каждый *Client самодостаточен, как и
    существующий паттерн Anthropic/Stub в этом файле.
    """

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "low") -> None:
        self._model = model
        self._effort = effort

    def classify_axes(
        self, *, target_query: str, tail_queries: list[str], rules: str,
        bold_terms: list[str] | None = None,
    ) -> AxisGroupingBatch:
        user_content = (
            f"Главный запрос страницы: {target_query!r}.\n"
            "Сгруппируй хвосты по правилу 1.4c/1.4d в семантические оси. "
            "Помни про второй проход (1.4d): опечатки бренда и синонимы термина НЕ "
            "выносить в отдельную ось, суммировать в CORE. Это касается и обычной "
            "кластеризации 1.4c в целом: если несколько модификаторов-хвостов "
            "означают по сути одно и то же (напр. 'на сегодня'/'действующие'/"
            "'рабочие'/'актуальные' — все про 'сейчас валиден') — это ОДНА ось "
            "с суммарным impr, не 3-4 отдельные почти повторяющие друг друга оси: "
            "дробление на много мелких синонимичных осей потом не проходит V4 "
            "(лимит на число KEEP_CONVERSION/NICHE H2 в Skeleton).\n\n"
            "axis_keywords — 1-2 САМЫХ частотных отдельных слова оси (не словосочетания "
            "и не фразы: 'сегодня', НЕ 'на сегодня'). Это НЕ список всех синонимов — "
            "дальше по коду все слова из axis_keywords проверяются как обязательный "
            "набор, встречающийся вместе в одном предложении, поэтому длинный список "
            "почти никогда не наберёт покрытие. Если у оси несколько синонимичных "
            "хвостов ('на сегодня'/'действующие'/'рабочие'/'актуальные' — про одно и "
            "то же), сложи их impr в ОДНУ ось (axis_name вроде 'актуальность') и "
            "перечисли синонимы в matched_queries, а axis_keywords оставь коротким — "
            "1-2 словами, которые реалистично стоят рядом в одном предложении.\n\n"
            "Хвосты:\n"
            + "\n".join(f"- {q}" for q in tail_queries)
            + _magnitude_block(bold_terms)
        )
        result = headless_claude_mod.call_structured(
            system_prompt=rules, user_content=user_content, output_model=AxisGroupingBatch,
            model=self._model, effort=self._effort,
        )
        assert isinstance(result, AxisGroupingBatch)
        return result

    def classify_headings(
        self, *, headings: list[str], axes: list[str], rules: str
    ) -> HeadingClassificationBatch:
        user_content = (
            "Классифицируй каждый заголовок конкурента как SEMANTIC или STRUCTURAL "
            "по правилу 1.4f (STRUCTURAL = Методология/Ответственная игра/FAQ/О компании/"
            "Автор/Источники; всё остальное содержательное — SEMANTIC). Если SEMANTIC — "
            "укажи ближайшую из наших осей.\n\n"
            f"Наши оси: {', '.join(axes)}\n\nЗаголовки конкурента:\n"
            + "\n".join(f"- {h}" for h in headings)
        )
        result = headless_claude_mod.call_structured(
            system_prompt=rules, user_content=user_content, output_model=HeadingClassificationBatch,
            model=self._model, effort=self._effort,
        )
        assert isinstance(result, HeadingClassificationBatch)
        return result

    def detect_gaps(
        self, *, target_query: str, competitor_snippets: list[str], rules: str
    ) -> GapProposalBatch:
        user_content = (
            f"Главный запрос: {target_query!r}. Прочитай сниппеты топ-10 ниже как читатель, "
            "не как чек-лист по категориям, и найди реальный пробел — то, чего систематически "
            "нет ни у одной из этих конкретных страниц.\n\n"
            "Предложи РОВНО 2 H2-заголовка на темы, не раскрытые ни у одного конкурента, и "
            "РОВНО 1 факт (цифра/расчёт/утверждение), которого нет ни у кого в топе. Не "
            "подгоняй находки под заранее заданные категории — если честный факт не находится, "
            "явно отрази это в evidence, не выдумывай цифру.\n\n"
            "Сниппеты топ-10:\n\n" + "\n\n---\n\n".join(competitor_snippets)
        )
        result = headless_claude_mod.call_structured(
            system_prompt=rules, user_content=user_content, output_model=GapProposalBatch,
            model=self._model, effort=self._effort,
        )
        assert isinstance(result, GapProposalBatch)
        return result

    def detect_consensus_topics(
        self,
        *,
        target_query: str,
        competitor_headings_by_source: dict[str, list[str]],
        already_covered_headings: list[str],
        min_coverage: int,
        rules: str,
    ) -> ConsensusTopicBatch:
        sources_block = "\n\n".join(
            f"[{name}]\n" + "\n".join(f"- {h}" for h in headings)
            for name, headings in competitor_headings_by_source.items()
        )
        covered_block = "\n".join(f"- {h}" for h in already_covered_headings) or "(пока ничего)"
        user_content = (
            f"Главный запрос страницы: {target_query!r}. Всего источников: {len(competitor_headings_by_source)}.\n\n"
            f"Заголовки H2/H3 по каждому источнику ниже:\n\n{sources_block}\n\n"
            f"Уже покрыто нашей страницей (не предлагай то же самое, включая близкие по "
            f"смыслу переформулировки):\n{covered_block}\n\n"
            f"Найди темы, которые раскрывает МИНИМУМ {min_coverage} из {len(competitor_headings_by_source)} "
            "источников (по-разному сформулированные, но по сути одна тема — считай одним пунктом), "
            "но которых НЕТ среди уже покрытого. Предложи до 5 таких тем как H2. Для каждой посчитай "
            "coverage_count — реальное число источников, где ты её нашёл (перечисли их в evidence по "
            "именам). Если ничего не набирает нужного покрытия — верни пустой список, не подгоняй."
        )
        result = headless_claude_mod.call_structured(
            system_prompt=rules, user_content=user_content, output_model=ConsensusTopicBatch,
            model=self._model, effort=self._effort,
        )
        assert isinstance(result, ConsensusTopicBatch)
        return result


class OpenRouterClassifierClient:
    """
    ClassifierClient-протокол поверх OpenRouter (openrouter.ai/api/v1/chat/completions,
    OpenAI-совместимый транспорт) — используется вместо AnthropicClassifierClient, когда
    ANTHROPIC_API_KEY недоступен/не нужен. Модель по умолчанию — google/gemini-3-flash-preview
    (бюджетно: ~$0.001 за вызов detect_gaps с вложенной Pydantic-схемой на реальном тесте).
    google/gemini-3-pro-preview существует как id на OpenRouter, но на момент проверки вернул
    "No endpoints found" — недоступна, использовать pro-вариант рано.

    Прогнано вживую 2026-08-17: classify_axes-подобный вызов (плоская схема) и detect_gaps
    (вложенная схема с $defs — GapProposalBatch.h2_proposals: list[GapH2Proposal]) — оба
    вернули валидный JSON, прошедший response_format={"type":"json_schema","strict":true}
    без ретраев. User-content — буквально те же формулировки, что у AnthropicClassifierClient
    (тот же паттерн, что Headless/Anthropic в этом файле).
    """

    DEFAULT_MODEL = "google/gemini-3-flash-preview"
    _ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

    def __init__(self, model: str = DEFAULT_MODEL, api_key: str | None = None, timeout_s: float = 60.0) -> None:
        import os

        self._model = model
        self._api_key = api_key or os.environ.get("OPENROUTER_API_KEY")
        if not self._api_key:
            raise RuntimeError("OPENROUTER_API_KEY не найден ни в аргументе, ни в окружении")
        self._timeout_s = timeout_s

    # Транзиентные сбои (обрыв соединения, 429, 5xx) на одном из ~3 OpenRouter-
    # вызовов Block A не должны ронять весь длинный прогон пайплайна — короткий
    # ретрай с экспоненциальной паузой. Невосстановимое (401/403/схема) — сразу
    # наружу.
    _MAX_ATTEMPTS = 4
    _BACKOFF_BASE_S = 2.0

    def _parse(self, *, system: str, user_content: str, output_format: type[BaseModel]) -> BaseModel:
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
                    "name": output_format.__name__,
                    "strict": True,
                    "schema": output_format.model_json_schema(),
                },
            },
        }
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}

        last_exc: Exception | None = None
        for attempt in range(self._MAX_ATTEMPTS):
            try:
                response = requests.post(
                    self._ENDPOINT, headers=headers, json=body, timeout=self._timeout_s
                )
                if response.status_code == 429 or 500 <= response.status_code < 600:
                    raise requests.exceptions.HTTPError(
                        f"OpenRouter {response.status_code}: {response.text[:500]}", response=response
                    )
                response.raise_for_status()
                payload = response.json()
                content = payload["choices"][0]["message"]["content"]
                return output_format.model_validate(json.loads(model_transport.strip_json_fence(content)))
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout,
                    requests.exceptions.HTTPError, requests.exceptions.ChunkedEncodingError) as exc:
                last_exc = exc
                if attempt == self._MAX_ATTEMPTS - 1:
                    break
                time.sleep(self._BACKOFF_BASE_S * (2 ** attempt))
        raise RuntimeError(f"OpenRouter не ответил после {self._MAX_ATTEMPTS} попыток: {last_exc}") from last_exc

    def classify_axes(
        self, *, target_query: str, tail_queries: list[str], rules: str,
        bold_terms: list[str] | None = None,
    ) -> AxisGroupingBatch:
        user_content = (
            f"Главный запрос страницы: {target_query!r}.\n"
            "Сгруппируй хвосты по правилу 1.4c/1.4d в семантические оси. "
            "Помни про второй проход (1.4d): опечатки бренда и синонимы термина НЕ "
            "выносить в отдельную ось, суммировать в CORE. Это касается и обычной "
            "кластеризации 1.4c в целом: если несколько модификаторов-хвостов "
            "означают по сути одно и то же (напр. 'на сегодня'/'действующие'/"
            "'рабочие'/'актуальные' — все про 'сейчас валиден') — это ОДНА ось "
            "с суммарным impr, не 3-4 отдельные почти повторяющие друг друга оси: "
            "дробление на много мелких синонимичных осей потом не проходит V4 "
            "(лимит на число KEEP_CONVERSION/NICHE H2 в Skeleton).\n\n"
            "axis_keywords — 1-2 САМЫХ частотных отдельных слова оси (не словосочетания "
            "и не фразы: 'сегодня', НЕ 'на сегодня'). Это НЕ список всех синонимов — "
            "дальше по коду все слова из axis_keywords проверяются как обязательный "
            "набор, встречающийся вместе в одном предложении, поэтому длинный список "
            "почти никогда не наберёт покрытие. Если у оси несколько синонимичных "
            "хвостов ('на сегодня'/'действующие'/'рабочие'/'актуальные' — про одно и "
            "то же), сложи их impr в ОДНУ ось (axis_name вроде 'актуальность') и "
            "перечисли синонимы в matched_queries, а axis_keywords оставь коротким — "
            "1-2 словами, которые реалистично стоят рядом в одном предложении.\n\n"
            "Хвосты:\n"
            + "\n".join(f"- {q}" for q in tail_queries)
            + _magnitude_block(bold_terms)
        )
        result = self._parse(system=rules, user_content=user_content, output_format=AxisGroupingBatch)
        assert isinstance(result, AxisGroupingBatch)
        return result

    def classify_headings(
        self, *, headings: list[str], axes: list[str], rules: str
    ) -> HeadingClassificationBatch:
        user_content = (
            "Классифицируй каждый заголовок конкурента как SEMANTIC или STRUCTURAL "
            "по правилу 1.4f (STRUCTURAL = Методология/Ответственная игра/FAQ/О компании/"
            "Автор/Источники; всё остальное содержательное — SEMANTIC). Если SEMANTIC — "
            "укажи ближайшую из наших осей.\n\n"
            f"Наши оси: {', '.join(axes)}\n\nЗаголовки конкурента:\n"
            + "\n".join(f"- {h}" for h in headings)
        )
        result = self._parse(system=rules, user_content=user_content, output_format=HeadingClassificationBatch)
        assert isinstance(result, HeadingClassificationBatch)
        return result

    def detect_gaps(
        self, *, target_query: str, competitor_snippets: list[str], rules: str
    ) -> GapProposalBatch:
        user_content = (
            f"Главный запрос: {target_query!r}. Прочитай сниппеты топ-10 ниже как читатель, "
            "не как чек-лист по категориям, и найди реальный пробел — то, чего систематически "
            "нет ни у одной из этих конкретных страниц.\n\n"
            "Предложи РОВНО 2 H2-заголовка на темы, не раскрытые ни у одного конкурента, и "
            "РОВНО 1 факт (цифра/расчёт/утверждение), которого нет ни у кого в топе. Не "
            "подгоняй находки под заранее заданные категории — если честный факт не находится, "
            "явно отрази это в evidence, не выдумывай цифру.\n\n"
            "Сниппеты топ-10:\n\n" + "\n\n---\n\n".join(competitor_snippets)
        )
        result = self._parse(system=rules, user_content=user_content, output_format=GapProposalBatch)
        assert isinstance(result, GapProposalBatch)
        return result

    def detect_consensus_topics(
        self,
        *,
        target_query: str,
        competitor_headings_by_source: dict[str, list[str]],
        already_covered_headings: list[str],
        min_coverage: int,
        rules: str,
    ) -> ConsensusTopicBatch:
        sources_block = "\n\n".join(
            f"[{name}]\n" + "\n".join(f"- {h}" for h in headings)
            for name, headings in competitor_headings_by_source.items()
        )
        covered_block = "\n".join(f"- {h}" for h in already_covered_headings) or "(пока ничего)"
        user_content = (
            f"Главный запрос страницы: {target_query!r}. Всего источников: {len(competitor_headings_by_source)}.\n\n"
            f"Заголовки H2/H3 по каждому источнику ниже:\n\n{sources_block}\n\n"
            f"Уже покрыто нашей страницей (не предлагай то же самое, включая близкие по "
            f"смыслу переформулировки):\n{covered_block}\n\n"
            f"Найди темы, которые раскрывает МИНИМУМ {min_coverage} из {len(competitor_headings_by_source)} "
            "источников (по-разному сформулированные, но по сути одна тема — считай одним пунктом), "
            "но которых НЕТ среди уже покрытого. Предложи до 5 таких тем как H2. Для каждой посчитай "
            "coverage_count — реальное число источников, где ты её нашёл (перечисли их в evidence по "
            "именам). Если ничего не набирает нужного покрытия — верни пустой список, не подгоняй."
        )
        result = self._parse(system=rules, user_content=user_content, output_format=ConsensusTopicBatch)
        assert isinstance(result, ConsensusTopicBatch)
        return result


class StubClassifierClient:
    """
    Детерминированный клиент для тестов и локальных прогонов state machine —
    не вызывает LLM, возвращает заранее заданные ответы. Тот же паттерн, что
    stub_agents.py в orchestrator/ (Этап 2): позволяет тестировать pipeline.py
    без сети и без ключа.
    """

    def __init__(
        self,
        axes_result: AxisGroupingBatch | None = None,
        headings_result: HeadingClassificationBatch | None = None,
        gaps_result: GapProposalBatch | None = None,
        consensus_topics_result: ConsensusTopicBatch | None = None,
    ) -> None:
        self.axes_result = axes_result or AxisGroupingBatch(axes=[])
        self.headings_result = headings_result or HeadingClassificationBatch(classifications=[])
        self.gaps_result = gaps_result or GapProposalBatch(
            h2_proposals=[
                GapH2Proposal(heading="stub-h2-1", rationale="stub", evidence="stub"),
                GapH2Proposal(heading="stub-h2-2", rationale="stub", evidence="stub"),
            ],
            fact_proposal=GapFactProposal(fact="stub-fact", rationale="stub", evidence="stub"),
        )
        self.consensus_topics_result = consensus_topics_result or ConsensusTopicBatch(proposals=[])
        self.calls: list[str] = []

    def classify_axes(
        self, *, target_query: str, tail_queries: list[str], rules: str,
        bold_terms: list[str] | None = None,
    ) -> AxisGroupingBatch:
        self.calls.append("classify_axes")
        return self.axes_result

    def classify_headings(
        self, *, headings: list[str], axes: list[str], rules: str
    ) -> HeadingClassificationBatch:
        self.calls.append("classify_headings")
        return self.headings_result

    def detect_gaps(
        self, *, target_query: str, competitor_snippets: list[str], rules: str
    ) -> GapProposalBatch:
        self.calls.append("detect_gaps")
        return self.gaps_result

    def detect_consensus_topics(
        self,
        *,
        target_query: str,
        competitor_headings_by_source: dict[str, list[str]],
        already_covered_headings: list[str],
        min_coverage: int,
        rules: str,
    ) -> ConsensusTopicBatch:
        self.calls.append("detect_consensus_topics")
        return self.consensus_topics_result
