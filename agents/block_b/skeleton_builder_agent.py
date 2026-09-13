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

import sys
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from agents import headless_claude as headless_claude_mod

_RULES_PATH = Path(__file__).resolve().parent.parent.parent / "rules" / "block_b_rules.md"

DEFAULT_MODEL = "claude-opus-5"


def load_rules_slice() -> str:
    return _RULES_PATH.read_text(encoding="utf-8")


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
    "Когда не стоит брать", "Таблицу сценариев выбора",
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
) -> str:
    mandatory_axes = [a for a in axes if a.get("class_1_4h") in {"MANDATORY_H2", "MANDATORY_MID"}]
    niche_axes = [a for a in axes if a.get("class_1_4h") == "NICHE_DIFFERENTIATOR"]
    keep_conversion_axes = [a for a in axes if a.get("class_1_4h") == "KEEP_CONVERSION"]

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
            f"NICHE_DIFFERENTIATOR осей или вершин-подсказок, не сокращай обязательный список."
        )

    return (
        f"Главный запрос страницы: {target_query!r}.\n\n"
        f"Обязательные оси (MANDATORY_H2/MANDATORY_MID) — каждая обязана получить H2/H3:\n"
        + "\n".join(f"- {a['axis_name']} (impr={a.get('impr_pct')}%)" for a in mandatory_axes)
        + "\n\nKEEP_CONVERSION оси (обязательны несмотря на низкий impr):\n"
        + "\n".join(f"- {a['axis_name']}" for a in keep_conversion_axes)
        + "\n\nNICHE_DIFFERENTIATOR оси (опционально, 0-2 штуки):\n"
        + "\n".join(f"- {a['axis_name']}" for a in niche_axes)
        + "\n\nВершины-подсказки для формулировки заголовков (A.7):\n"
        + "\n".join(f"- {v}" for v in vertex_hints[:15])
        + "\n\nH2-предложения, одобренные человеком по итогам GAP-анализа конкурентов (A.11) — "
        "ОБЯЗАТЕЛЬНО включи КАЖДОЕ без исключения как отдельный H2 (не пропускай ни одно "
        "молча — если тебе кажется, что оно похоже на что-то из списка reserved ниже, это "
        "НЕ повод его выбросить: reserved-список — это то, что добавит код ОТДЕЛЬНО, а не "
        "признак дубликата):\n"
        + "\n".join(f"- {p.get('heading')} — {p.get('rationale')}" for p in accepted_gap_h2)
        + intent_block
        + "\n\nПострой Skeleton по правилу 5.1e (V1-V4 из rules) и формулам F1-F9. "
        f"НЕ включай в rows: {', '.join(reserved)} — эти строки добавляет код отдельно "
        "(baseline_builder.py) на ЭТОЙ странице, их дублирование в твоём ответе блокирует гейт."
        + count_line
        + "\n\ngsc_axis_ref — ОДНА ось, точное имя axis_name из списков выше, без изменений. "
        "Если несколько мелких осей по смыслу — варианты одного явления и естественно "
        "закрываются одним H2 (напр. 'на сегодня'/'действующие'/'рабочие'/'актуальные' — "
        "всё про актуальность кода), НЕ склеивай их через '/' или любой разделитель в "
        "одну строку — это не пройдёт проверку V2. Укажи только axis_name той оси, у "
        "которой impr выше остальных в этой группе; остальные не потеряются — они и так "
        "ниже порога обязательного покрытия."
    )


class SkeletonBuilderClient(Protocol):
    def build_content_skeleton(
        self, *, axes: list[dict], vertex_hints: list[str], accepted_gap_h2: list[dict], target_query: str,
        rules: str, target_h2_count: tuple[int, int] | None = None, reserved_headings: list[str] | None = None,
        intent_candidates: list[dict] | None = None,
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
        intent_candidates: list[dict] | None = None,
    ) -> SkeletonBuildResult:
        user_content = build_skeleton_user_content(
            axes=axes, vertex_hints=vertex_hints, accepted_gap_h2=accepted_gap_h2, target_query=target_query,
            target_h2_count=target_h2_count, reserved_headings=reserved_headings,
            intent_candidates=intent_candidates,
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
        intent_candidates: list[dict] | None = None,
    ) -> SkeletonBuildResult:
        user_content = build_skeleton_user_content(
            axes=axes, vertex_hints=vertex_hints, accepted_gap_h2=accepted_gap_h2, target_query=target_query,
            target_h2_count=target_h2_count, reserved_headings=reserved_headings,
            intent_candidates=intent_candidates,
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
                return SkeletonBuildResult.model_validate(json.loads(content))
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
        intent_candidates: list[dict] | None = None,
    ) -> SkeletonBuildResult:
        user_content = build_skeleton_user_content(
            axes=axes, vertex_hints=vertex_hints, accepted_gap_h2=accepted_gap_h2, target_query=target_query,
            target_h2_count=target_h2_count, reserved_headings=reserved_headings,
            intent_candidates=intent_candidates,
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
        intent_candidates: list[dict] | None = None,
    ) -> SkeletonBuildResult:
        self.calls += 1
        self.last_kwargs = {
            "axes": axes, "vertex_hints": vertex_hints, "accepted_gap_h2": accepted_gap_h2,
            "target_query": target_query, "target_h2_count": target_h2_count, "reserved_headings": reserved_headings,
            "intent_candidates": intent_candidates,
        }
        return self.result
