"""
Гейты пайплайна A->B->C->D->E (правило 5.1c + связанные правила 1.4h/5.1e/9.1c/3.4/
3.5/3.11/4.1c/4.1f/9.6b/5.1i). Источник правды — Master Prompt v6.6, ТЗ раздел 6.

Каждый гейт — чистая функция от одного артефакта (как в примере ТЗ:
`gate_a_to_b(block_a: BlockAArtifact) -> GateResult`), без побочных эффектов.
Гейт-фейл — штатный сценарий (ТЗ 2.1), поэтому гейты никогда не бросают исключения
по бизнес-причинам — только возвращают GateResult с status=FAILED/BLOCKED_HUMAN_REVIEW
и retry_step. Ретрай/эскалация — это orchestrator/retry_policy.py, не этот файл.

Где гейт зависит от секции block_a.json, которая может отсутствовать на проекте
(FlexibleSection.available=False — см. Этап 1), гейт не блокирует пайплайн: условие,
которое принципиально нельзя проверить без источника, помечается как warning и
пропускается, а не проваливается. Это осознанное решение — иначе проект без GSC
никогда не прошёл бы гейт A->B.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from schemas import block_a as A
from schemas import block_b as B
from schemas import block_c as C
from schemas import block_d as D
from schemas import block_e as E
from schemas.common import (
    CITATION_RETRY_SCOPE_SEP, NATURALNESS_RETRY_TAG, UNVERIFIED_FACT_RETRY_TAG, GateStatus, PipelineBlock,
)

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# Результат гейта
# ---------------------------------------------------------------------------


class GateResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gate_name: str
    status: GateStatus
    retry_step: int | None = Field(
        None, description="Шаг раздела 5.1 (1-19), на который нужно откатиться при FAILED"
    )
    reason: str
    warnings: list[str] = Field(default_factory=list)
    retry_scope: list[str] | None = Field(
        None,
        description=(
            "Идентификаторы конкретных элементов блока (h2_ref/heading_path), которые "
            "гейт может назвать поимённо как причину провала — позволяет раннеру блока "
            "перегенерировать только их, а не блок целиком (см. orchestrator/state_machine.py "
            "_run_block). None означает 'гейт не может сузить' (напр. проверки на весь текст "
            "страницы разом, вроде citation groups) — честно, не выдумывается, если гейт этого "
            "не знает."
        ),
    )

    @property
    def passed(self) -> bool:
        return self.status == GateStatus.PASSED


# ---------------------------------------------------------------------------
# Карта "шаг раздела 5.1 -> блок пайплайна" (таблица правила 5.1c)
# ---------------------------------------------------------------------------

STEP_TO_BLOCK: dict[int, PipelineBlock] = {
    1: PipelineBlock.A, 2: PipelineBlock.A, 3: PipelineBlock.A,
    4: PipelineBlock.A, 5: PipelineBlock.A,
    6: PipelineBlock.B, 7: PipelineBlock.B,
    8: PipelineBlock.C, 9: PipelineBlock.C, 10: PipelineBlock.C,
    11: PipelineBlock.C, 12: PipelineBlock.C, 13: PipelineBlock.C, 14: PipelineBlock.C,
    15: PipelineBlock.D, 16: PipelineBlock.D, 17: PipelineBlock.D,
    18: PipelineBlock.E, 19: PipelineBlock.E,
}


def step_to_block(step: int) -> PipelineBlock:
    if step not in STEP_TO_BLOCK:
        raise ValueError(f"Шаг {step} вне диапазона 1-19 раздела 5.1")
    return STEP_TO_BLOCK[step]


# ---------------------------------------------------------------------------
# Гейт A -> B (правило 5.1c, пример в ТЗ раздел 6; данные — правило 1.4c/1.4d)
# ---------------------------------------------------------------------------


# Норма объёма выгрузки GSC по типу страницы (v8.2 LITE, п.2.3: "Минимум 500
# запросов / 30 000 impr для pillar; 150 / 5 000 для niche"). Hub трактуется как
# pillar-норма — источник не даёт для hub отдельных цифр (v6.6, 9.6e, даёт более
# грубую 3-уровневую таблицу 40-80/200-500/500-850, здесь используется более
# однозначная 2-уровневая норма v8.2, ближе к нашему 3-значному PageType enum).
_MIN_GSC_QUERIES_BY_PAGE_TYPE: dict[str, int] = {"niche": 150, "pillar": 500, "hub": 500}


def gate_a_to_b(block_a: "A.BlockAArtifact") -> GateResult:
    """Каждая ось из A.1 с impr>=3% должна иметь хотя бы одну морфо-группу."""

    section = block_a.a1_gsc_axes
    if not section.available or not isinstance(section.data, dict):
        return GateResult(
            gate_name="A->B",
            status=GateStatus.PASSED,
            reason="a1_gsc_axes недоступна на проекте (нет GSC) — условие impr>=3% неприменимо",
            warnings=["Гейт A->B пропущен по impr-осям: нет источника GSC"],
        )

    axes = section.data.get("axes")
    if not isinstance(axes, list):
        return GateResult(
            gate_name="A->B", status=GateStatus.PASSED,
            reason="a1_gsc_axes.data не содержит списка 'axes' — нечего проверять",
            warnings=["a1_gsc_axes.data имеет неожиданную форму, ключ 'axes' отсутствует"],
        )

    warnings: list[str] = []
    page_type = block_a.niche_config.niche.page_type.value
    min_queries = _MIN_GSC_QUERIES_BY_PAGE_TYPE.get(page_type)
    query_count = section.data.get("query_count")
    if min_queries is not None and isinstance(query_count, int) and query_count < min_queries:
        warnings.append(
            f"Объём выгрузки GSC ({query_count} запросов) ниже нормы для page_type={page_type!r} "
            f"(>= {min_queries}, правило 9.6e/v8.2 п.2.3) — часть длинного хвоста может быть не видна."
        )

    missing = [
        ax.get("axis_name", "?")
        for ax in axes
        if isinstance(ax, dict) and ax.get("impr_pct", 0) >= 3 and not ax.get("morph_groups")
    ]
    if missing:
        return GateResult(
            gate_name="A->B", status=GateStatus.FAILED, retry_step=5,
            reason=f"Оси с impr>=3% без морфо-группы: {missing}", warnings=warnings,
        )
    return GateResult(
        gate_name="A->B", status=GateStatus.PASSED,
        reason="Все оси impr>=3% имеют хотя бы одну морфо-группу", warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Гейт B -> C (тест 1.5 на дубли + Skeleton Matrix Validation V1-V4, правило 5.1e)
# ---------------------------------------------------------------------------

# Норма числа content-H2 по типу страницы (v8.2 LITE, п.3.1): niche 5-8, pillar
# 8-12 (до 16 при широкой семантике — верхняя граница здесь объединена), hub 12-16.
# Публичная константа (не _-префикс): skeleton_builder_agent.py передаёт её в LLM-промпт
# как целевой диапазон ДО генерации, а не только проверяет постфактум этим же гейтом —
# единый источник правды для обеих точек, не 2 копии чисел.
H2_COUNT_NORMS_BY_PAGE_TYPE: dict[str, tuple[int, int]] = {"niche": (5, 8), "pillar": (8, 16), "hub": (12, 16)}


def _page_type_warnings_b(block_b: "B.BlockBArtifact") -> list[str]:
    if block_b.meta.page_type is None:
        return []
    page_type = block_b.meta.page_type.value
    lo, hi = H2_COUNT_NORMS_BY_PAGE_TYPE.get(page_type, (0, 999))
    content_h2_count = sum(1 for r in block_b.skeleton if r.role == B.SkeletonSectionRole.CONTENT)
    if not (lo <= content_h2_count <= hi):
        return [
            f"Число content-H2 ({content_h2_count}) вне нормы для page_type={page_type!r} "
            f"({lo}-{hi}, v8.2 LITE п.3.1)"
        ]
    return []


# V2 (охват осей impr>=2%), V3 (охват KEEP_CONVERSION-осей) и V4 (структурный
# баланс числа H2 по ролям) временно смягчены оператором 2026-09-20 с FAILED
# (откат на Шаг 6) до warning: на реальных прогонах эта тройка формальных
# количественных норм — не логическая поломка skeleton (тем ведает V1 и тест
# 1.5 на дубли, они остаются блокирующими) — регулярно не проходила с первой
# попытки из-за пограничных значений (напр. KEEP_CONVERSION H2 = 3 вместо
# нормы 1-2), и цикл ретраев на стыке B->C сжигал лимиты токенов/времени, ни
# разу реально не поправляя данные ко второй попытке. Сами проверки по-прежнему
# считаются и остаются видны оператору в GateResult.warnings — выключен только
# БЛОК гейта. Чтобы вернуть жёсткую блокировку — поставить нужный флаг в True.
ENFORCE_V2_AXIS_COVERAGE = False
ENFORCE_V3_KEEP_CONVERSION_COVERAGE = False
ENFORCE_V4_STRUCTURAL_BALANCE = False


def gate_b_to_c(block_b: "B.BlockBArtifact") -> GateResult:
    warnings = _page_type_warnings_b(block_b)

    # Ф3 SIC (SPEC-перестройка legalbet-text, 2.2): None = semantic_gap_client
    # не передан этому прогону — не считаем пороги, не 0/0 как "провалено".
    # WARNING сразу, не жёсткий блокер — та же калибровочная осторожность,
    # что у Ф28/AS8/анти-AI словарей (см. Фаза 1): heuristic-покрытие по
    # пересечению нормализованных слов не проверено на реальных прогонах.
    sic = block_b.subintent_coverage
    if sic is not None and not sic.is_ok:
        warnings.append(
            f"Ф3 SIC: покрытие подинтентов ниже порога — ядро {sic.sic_core:.0%} "
            f"(цель 100%), периферия {sic.sic_peripheral:.0%} (цель >=60%). "
            f"Незакрытое ядро: {sic.uncovered_core_phrasings}"
        )

    dupes = block_b.exact_duplicate_headings
    if dupes:
        return GateResult(
            gate_name="B->C", status=GateStatus.FAILED, retry_step=6,
            reason=f"Тест 1.5: дублирующиеся заголовки H2/H3: {dupes}", warnings=warnings,
        )

    v = block_b.validation

    invalid_v1 = [r.heading for r in v.v1_results if not r.is_valid]
    if invalid_v1:
        return GateResult(
            gate_name="B->C", status=GateStatus.FAILED, retry_step=6,
            reason=f"V1: класс оси недопустим для H2 (правило 1.4h/5.1e): {invalid_v1}", warnings=warnings,
        )

    uncovered_v2 = [a.axis_name for a in v.v2_axis_coverage if a.covered_by is None]
    if uncovered_v2:
        msg = f"V2: оси impr>=2% без точки входа в Skeleton: {uncovered_v2}"
        if ENFORCE_V2_AXIS_COVERAGE:
            return GateResult(gate_name="B->C", status=GateStatus.FAILED, retry_step=6, reason=msg, warnings=warnings)
        warnings.append(f"{msg} (смягчено до warning, ENFORCE_V2_AXIS_COVERAGE=False)")

    uncovered_v3 = [a.axis_name for a in v.v3_keep_conversion_coverage if a.covered_by is None]
    if uncovered_v3:
        msg = f"V3: KEEP_CONVERSION оси без H2/H3: {uncovered_v3}"
        if ENFORCE_V3_KEEP_CONVERSION_COVERAGE:
            return GateResult(gate_name="B->C", status=GateStatus.FAILED, retry_step=6, reason=msg, warnings=warnings)
        warnings.append(f"{msg} (смягчено до warning, ENFORCE_V3_KEEP_CONVERSION_COVERAGE=False)")

    b4 = v.v4_structural_balance
    problems: list[str] = []
    if b4.definitional_count < 1:
        problems.append("нет DEFINITIONAL H2")
    if b4.catalog_with_f7_table_count < 1:
        problems.append("нет каталога инстансов с F7-таблицей")
    if b4.procedural_count < 1:
        problems.append("нет PROCEDURAL H2")
    if not (0 <= b4.conditional_count <= 1):
        problems.append(f"CONDITIONAL H2/H3 = {b4.conditional_count}, норма 0-1")
    if not (1 <= b4.keep_conversion_count <= 2):
        problems.append(f"KEEP_CONVERSION H2 = {b4.keep_conversion_count}, норма 1-2")
    if not (0 <= b4.niche_differentiator_count <= 2):
        problems.append(f"NICHE_DIFFERENTIATOR H2 = {b4.niche_differentiator_count}, норма 0-2")
    if problems:
        msg = "V4 структурный баланс нарушен: " + "; ".join(problems)
        if ENFORCE_V4_STRUCTURAL_BALANCE:
            return GateResult(gate_name="B->C", status=GateStatus.FAILED, retry_step=6, reason=msg, warnings=warnings)
        warnings.append(f"{msg} (смягчено до warning, ENFORCE_V4_STRUCTURAL_BALANCE=False)")

    return GateResult(
        gate_name="B->C", status=GateStatus.PASSED, reason="Тест 1.5 и V1 пройдены (V2-V4 — см. warnings)", warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Гейт C -> D (Snippet Sentence Score >= 0.9 для каждого пассажа, правило 9.1c)
# ---------------------------------------------------------------------------


# Правило 9.1c (Snippet Sentence Score >= 0.9 у КАЖДОГО пассажа) было временно
# отключено оператором 2026-09-16 (ловило семантически верные, но не буквально
# фразированные формулировки, дорогие полные перегенерации ради формальности).
# Возвращено обратно оператором 2026-09-21 вместе с ENFORCE_EDITOR_MAJOR_BLOCKS —
# решение убрать все смягчения разом, раз строгим уже стало правило 2.15
# (ENFORCE_IMPERATIVE_RULE ниже): смягчать один блокер и оставлять жёстким
# соседний непоследовательно. Метрика по-прежнему считается и лежит в
# block_c.passages[].audit.snippet_sentence_score, если понадобится снова
# смягчить — вернуть False.
ENFORCE_SNIPPET_SENTENCE_SCORE = True

# Правило 2.15 (императивы вне двух допустимых случаев — дедлайн/пошаговая
# инструкция) до 2026-09-21 существовало только на бумаге: passage_auditor его
# ловил (SemanticAuditResult.naturalness_issues), но результат уходил только в
# GateResult.warnings — не блокировал ничего, поэтому нарушения регулярно
# доезжали до публикации (прямой вопрос оператора: "а тогда зачем правила, если
# модель не следует"). Теперь блокирует: каждый пассаж с хотя бы одним
# naturalness_issues-замечанием, буквально цитирующим "2.15", проваливает
# гейт и уходит в точечный retry_scope (NATURALNESS_RETRY_TAG, см.
# schemas/common.py) — та же механика точечной правки, что у цитатных фраз в
# gate_e_to_publish ниже, не слепая полная пересборка Block C.
ENFORCE_IMPERATIVE_RULE = True

# editor_review.severity="major" — история качелей: изначально (2026-09-17)
# чисто текстовый warning; после реального прогона, где оператор прочитал
# черновик и оценил структуру как "кал", сделали блокирующим; 2026-09-20
# смягчено обратно до warning (editor_agent отдавал "major" почти на каждом
# прогоне, откат на Шаг 8 сжигал лимиты, не успевая поправить текст за 1-2
# попытки). 2026-09-21 — снова блокирующее: оператор прямо попросил убрать
# все смягчения ("раньше не было императивов") после того, как 2.15
# (ENFORCE_IMPERATIVE_RULE выше) стало жёстким по этой же логике — держать один
# блокер строгим, а рядом стоящий смягчённым, значит не факт-чекинг, а лотерея.
# Если снова начнёт душить публикацию систематически — вернуть False, это не
# навсегда закрытый вопрос.
ENFORCE_EDITOR_MAJOR_BLOCKS = True


def gate_c_to_d(block_c: "C.BlockCArtifact") -> GateResult:
    # editor_review is None (editor не передан раннеру) -> проверка пропускается,
    # не блокирует — тот же принцип, что у FlexibleSection.available=False в
    # Block A (см. докстринг файла).
    warnings: list[str] = []
    if block_c.editor_review is not None and block_c.editor_review.severity == "major":
        msg = f"editor[major]: {block_c.editor_review.overall_assessment}"
        if ENFORCE_EDITOR_MAJOR_BLOCKS:
            return GateResult(gate_name="C->D", status=GateStatus.FAILED, retry_step=8, reason=msg)
        warnings.append(f"{msg} (смягчено до warning, ENFORCE_EDITOR_MAJOR_BLOCKS=False)")

    imperative_rows = [
        (p.h2_ref, issue)
        for p in block_c.passages
        for issue in p.audit.naturalness_issues
        if "2.15" in issue
    ]
    if imperative_rows and ENFORCE_IMPERATIVE_RULE:
        scope_entries = [
            f"{heading}{CITATION_RETRY_SCOPE_SEP}{NATURALNESS_RETRY_TAG}{issue}"
            for heading, issue in imperative_rows
        ]
        return GateResult(
            gate_name="C->D", status=GateStatus.FAILED, retry_step=9,
            reason=f"2.15: приказной тон вне двух допустимых случаев у пассажей: "
                   f"{sorted({h for h, _ in imperative_rows})}",
            retry_scope=scope_entries,
        )
    if imperative_rows:
        warnings.append(
            f"2.15: приказной тон у {len({h for h, _ in imperative_rows})} пассажей "
            f"(смягчено до warning, ENFORCE_IMPERATIVE_RULE=False)"
        )

    failing = [
        p.h2_ref for p in block_c.passages
        if p.audit.snippet_sentence_score.score < 0.9
    ]
    if failing and ENFORCE_SNIPPET_SENTENCE_SCORE:
        return GateResult(
            gate_name="C->D", status=GateStatus.FAILED, retry_step=9,
            reason=f"Snippet Sentence Score < 0.9 у пассажей (вернуться к Шагу 9): {failing}",
        )
    reason = "Все пассажи имеют Snippet Sentence Score >= 0.9"
    if failing:
        reason = (
            f"Snippet Sentence Score < 0.9 у {len(failing)} пассажей, но проверка "
            f"временно отключена оператором (ENFORCE_SNIPPET_SENTENCE_SCORE=False): {failing}"
        )
    return GateResult(
        gate_name="C->D", status=GateStatus.PASSED,
        reason=reason, warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Гейт D -> E (isImplicit=false; >=3 канала high-PS; Verified_Source != UNVERIFIED)
# ---------------------------------------------------------------------------


def gate_d_to_e(block_d: "D.BlockDArtifact") -> GateResult:
    if block_d.page_roles.is_implicit:
        return GateResult(
            gate_name="D->E", status=GateStatus.FAILED, retry_step=8,
            reason="isImplicit главной сущности = true — перестроить lead-формулу (Шаг 8)",
        )

    # Смягчено до warning (не блокирует гейт): правило 3.5 требует TITLE + CONTENT +
    # один из META/ALT/ANCHOR_ONSITE для high-PS триплета, но ALT/ANCHOR_ONSITE в
    # этом пайплайне не собираются вообще (нет данных об изображениях/внутренней
    # перелинковке — см. docstring mention_channels.py) — единственная реальная
    # альтернатива TITLE+CONTENT это Meta, короткое поле на всю страницу, физически
    # не вмещающее формулировки больше 1-2 триплетов разом. Жёсткий блок здесь душил
    # бы публикацию систематически, не по вине конкретного прогона.
    # Text-level UNVERIFIED-заявки (правило 3.11, применённое к сырому тексту
    # пассажа — см. hallucination_audit.find_text_claims, 2026-09-21, "есть
    # странные расхождения в тексте, не только триплеты") — проверяется ДО
    # триплетов: если в самой прозе уже сидит непроверенная цифра, чинить надо
    # Block C (retry_step=8), не тратить ретрай Block D на триплеты того же
    # пассажа, пока прозу не поправили.
    unverified_text = block_d.unverified_text_claims
    if unverified_text:
        affected_text_headings = sorted({c.heading_path for c in unverified_text})
        scope_entries = [
            f"{c.heading_path}{CITATION_RETRY_SCOPE_SEP}{UNVERIFIED_FACT_RETRY_TAG}{c.claim_text}"
            for c in unverified_text
        ]
        return GateResult(
            gate_name="D->E", status=GateStatus.FAILED, retry_step=8,
            reason=f"3.11: заявки в тексте без подтверждения ни PFS, ни конкурентами: "
                   f"{affected_text_headings}",
            retry_scope=scope_entries,
        )

    warnings: list[str] = []
    missing_channels = [t.index for t in block_d.high_ps_triplets_missing_channels]
    if missing_channels:
        warnings.append(
            f"high-PS триплеты (PS>=8, топ-12 страницы) с <3 mention channels (правило 3.5): "
            f"№{missing_channels} — не блокирует публикацию: ALT/ANCHOR_ONSITE как 3-й канал "
            "недоступны в этом пайплайне, задача на будущее — собрать эти данные."
        )

    unverified = [t.index for t in block_d.unverified_triplets]
    if unverified:
        # heading_path (не index) — потому что раннер Block D перегенерирует по
        # пассажам (h2_ref), а не по отдельным триплетам внутри пассажа: у одного
        # пассажа обычно несколько триплетов, регенерировать их поодиночке нельзя
        # (одиночный триплет вне контекста своего пассажа не воспроизвести).
        affected_headings = sorted({t.heading_path for t in block_d.unverified_triplets})
        return GateResult(
            gate_name="D->E", status=GateStatus.FAILED, retry_step=16,
            reason=f"Триплеты с Verified_Source=UNVERIFIED, не прошли Hallucination Audit "
                   f"(правило 3.11): №{unverified}",
            warnings=warnings,
            retry_scope=affected_headings,
        )

    return GateResult(
        gate_name="D->E", status=GateStatus.PASSED,
        reason="isImplicit=false, Verified_Source в норме"
        + (" (mention channels — см. warnings)" if warnings else ", mention channels в норме"),
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Гейт E -> publish (4-в-1 + consensus/Human Gate + score L5 + финальный чек-лист)
# ---------------------------------------------------------------------------


def gate_e_to_publish(block_e: "E.BlockEArtifact") -> GateResult:
    four = block_e.four_in_one_yandex_check
    warnings: list[str] = []

    if not four.citation_groups.all_closed:
        unsatisfied_rows = four.citation_groups.unsatisfied
        unsatisfied = [r.phrase for r in unsatisfied_rows]
        # retry_scope точечный (2026-09-21, по запросу оператора — "полная
        # пересборка Block C ради 1-2 фраз слишком дорогая, второй промпт должен
        # быть с явной правкой, не слепым повтором"): "heading :: phrase" на
        # каждую (заголовок, недостающая фраза) пару, где заголовок — content-
        # пассаж, УЖЕ содержащий фразу хотя бы раз (headings_with_occurrence,
        # см. CitationGroupAuditRow) — безопасный кандидат на усиление, тема уже
        # раскрыта там. Фразы, которых нет НИГДЕ на странице (headings_with_
        # occurrence пуст), сюда не попадают — для них нет надёжного заголовка-
        # кандидата, честнее уйти в полную пересборку, чем гадать; если таких
        # большинство — retry_scope в итоге пуст, и block_c_runner сам трактует
        # None/пустой список как "перегенерировать всё" (см. её докстринг).
        scope_entries = [
            f"{heading}{CITATION_RETRY_SCOPE_SEP}{row.phrase}"
            for row in unsatisfied_rows
            for heading in row.headings_with_occurrence
        ]
        return GateResult(
            gate_name="E->publish", status=GateStatus.FAILED, retry_step=8,
            reason=f"4.1f: цитатные группы не закрыты буквальными вхождениями: {unsatisfied}",
            retry_scope=scope_entries or None, warnings=warnings,
        )

    if not four.bert_fields.all_4_fields_ok:
        bad_fields = [f.field.value for f in four.bert_fields.fields if not f.all_words_present]
        return GateResult(
            gate_name="E->publish", status=GateStatus.FAILED, retry_step=8,
            reason=f"4.1c: BERT-поля без буквальных слов главного запроса: {bad_fields}",
            warnings=warnings,
        )

    # Ф28 (SPEC-перестройка legalbet-text, 2026-09-24): Title сужает тему словом,
    # которого нет ни в H1, ни в составе content-H2. Смягчено до warning сразу
    # (в отличие от Ф27 ниже) — лексический heuristic-детект без морфологии/LLM
    # ложноположит на минимальных фикстурах и коротких страницах (проверено:
    # 1-пассажная тестовая фикстура ловит "регистрацию" как несогласованное,
    # хотя H1 покрывает то же смыслом через "получить" — тот же урок, что уже
    # был с V2-V4 в gate_b_to_c: не блокировать непроверенным на когорте
    # порогом). Калибровать на реальных лидер/середина парах прежде чем
    # заводить ENFORCE_TITLE_H2_ALIGNMENT.
    if not block_e.title_alignment.is_aligned:
        warnings.append(
            f"Ф28: Title сужает тему словами, не раскрытыми в H1/структуре: "
            f"{block_e.title_alignment.uncovered_markers}"
        )

    # AS8 Topic Drift (SPEC-перестройка legalbet-text, 2026-09-24): та же логика
    # смягчения, что у Ф28 — устойчивый дискриминант в SPEC, но чёрный список
    # excluded_topics конкретной ниши здесь не откалиброван (заполняется
    # оператором вручную, легко переспамить или недосыпать термов) — warning.
    if not block_e.topic_drift.is_ok:
        warnings.append(
            f"AS8: доля блоков с уходом в смежную нишу {block_e.topic_drift.drift_ratio:.0%} "
            f"выше нормы (<=29%): {block_e.topic_drift.drifted_headings}"
        )

    # Ф27 (SPEC-перестройка legalbet-text, 2026-09-24): одно и то же число под
    # одним словом-риск-термом в разных местах страницы (block_e.internal_
    # consistency, см. hallucination_audit.find_inconsistent_counts) —
    # блокирует. retry_scope здесь НЕ точечный, в отличие от цитатных групп
    # выше: find_inconsistent_counts работает по full_text без привязки
    # найденного числа к конкретному H2 (сама фраза встречается в нескольких
    # местах, откуда именно — не восстановить без attribution по секциям),
    # так что честнее откатить Block C целиком (retry_scope=None), чем
    # угадывать заголовок.
    if block_e.internal_consistency:
        return GateResult(
            gate_name="E->publish", status=GateStatus.FAILED, retry_step=8,
            reason=f"Ф27: внутренняя непротиворечивость чисел нарушена: {block_e.internal_consistency}",
            warnings=warnings,
        )

    # site-wide fact confidence (SPEC-перестройка legalbet-text, 1.8): та же
    # идея, что Ф27 выше, но сверка с каноном fact_library/<vertical>/, не
    # внутристранично. WARNING, не блокер — буквальный поиск predicate_label
    # ещё не проверен на реальных прогонах (та же осторожность, что у Ф28/AS8).
    if block_e.library_consistency:
        warnings.append(f"site-wide fact confidence: расхождение с fact_library: {block_e.library_consistency}")

    # Правило 9.6b + ТЗ раздел 7: факт высокого риска без верификации -> НЕ retry,
    # а точечный Human Gate. Страница получает статус ready_blocked, не откатывается
    # на предыдущий блок автоматически.
    blocking_facts = block_e.consensus_check.blocking_facts
    if blocking_facts:
        return GateResult(
            gate_name="E->publish",
            status=GateStatus.BLOCKED_HUMAN_REVIEW,
            reason=(
                "9.6b: факты высокого риска без верификации требуют ручной проверки: "
                + str([f.fact for f in blocking_facts])
            ),
            warnings=warnings + [f"{f.fact}: {f.action}" for f in blocking_facts],
        )

    gap_unpassed = [
        item.item_no
        for item in block_e.gap_checklist
        if item.item_type == E.ChecklistItemType.BLOCKING and item.passed is not True
    ]
    if gap_unpassed:
        return GateResult(
            gate_name="E->publish", status=GateStatus.FAILED, retry_step=8,
            reason=f"1.5: блокирующие GAP-строки (E.6) не закрыты в Skeleton/FAQ: №{gap_unpassed}",
            warnings=warnings,
        )

    l5 = next((layer for layer in block_e.score_audit.layers if layer.layer.value == "L5"), None)
    if l5 is not None and l5.meets_target is False:
        return GateResult(
            gate_name="E->publish", status=GateStatus.FAILED, retry_step=8,
            reason=f"5.1i: слой L5 (Пайплайн) score={l5.score_pct}% ниже целевых {l5.target_pct}%",
            warnings=warnings,
        )

    blocking_unpassed = [
        item.item_id
        for item in block_e.final_checklist
        if item.item_type == E.ChecklistItemType.BLOCKING and item.passed is not True
    ]
    if blocking_unpassed:
        return GateResult(
            gate_name="E->publish", status=GateStatus.FAILED, retry_step=8,
            reason=f"Блокирующие пункты финального чек-листа не пройдены: {blocking_unpassed}",
            warnings=warnings,
        )

    return GateResult(
        gate_name="E->publish", status=GateStatus.PASSED,
        reason="4-в-1, Ф27 непротиворечивость, consensus check, L5 score и финальный чек-лист — без блокеров"
        + (" (Ф28 — см. warnings)" if warnings else ""),
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Реестр гейтов — для оркестратора, чтобы не хардкодить if/elif по блокам
# ---------------------------------------------------------------------------

GateFn = Callable[[Any], GateResult]

GATES_BY_FROM_BLOCK: dict[PipelineBlock, GateFn] = {
    PipelineBlock.A: gate_a_to_b,
    PipelineBlock.B: gate_b_to_c,
    PipelineBlock.C: gate_c_to_d,
    PipelineBlock.D: gate_d_to_e,
    PipelineBlock.E: gate_e_to_publish,
}


# ---------------------------------------------------------------------------
# [TODO]-маркер сканер (не гейт: ничего не блокирует сам по себе, только находит).
#
# Условность "не придумывай факт — вставь [TODO: нужен реальный источник]" (см.
# NOTE_HONESTY в scripts/run_end_to_end_legalbet_bookmakers_hub.py и аналогичных
# скриптах) до сих пор проверялась только человеком через grep после генерации —
# ни один гейт не читал текст на предмет этого маркера. scan_for_todo_markers()
# даёт scripts/run_pipeline.py то же самое программно, до публикации, а не после.
# Чистая функция без побочных эффектов — решение, что делать с находками
# (спросить оператора, отказаться публиковать), принимает вызывающий код.
# ---------------------------------------------------------------------------


class TodoMarkerHit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    location: str = Field(..., description="Где найден маркер, напр. 'lead', 'passage:Заголовок H2', 'faq:Вопрос'")
    context: str = Field(..., description="Фрагмент текста вокруг маркера, для показа оператору")


_TODO_MARKER = "[TODO"
_CONTEXT_RADIUS = 80


def _find_todo_hits(location: str, text: str) -> list["TodoMarkerHit"]:
    hits: list[TodoMarkerHit] = []
    start = 0
    while True:
        idx = text.find(_TODO_MARKER, start)
        if idx == -1:
            break
        lo = max(0, idx - _CONTEXT_RADIUS)
        hi = min(len(text), idx + _CONTEXT_RADIUS)
        hits.append(TodoMarkerHit(location=location, context=text[lo:hi]))
        start = idx + len(_TODO_MARKER)
    return hits


def scan_for_todo_markers(block_c: "C.BlockCArtifact") -> list["TodoMarkerHit"]:
    """Ищет буквальный маркер '[TODO' во всех свободнотекстовых полях block_c.json."""
    hits: list[TodoMarkerHit] = []
    hits += _find_todo_hits("lead", block_c.lead.text)
    for p in block_c.passages:
        hits += _find_todo_hits(f"passage:{p.h2_ref}", p.text)
    for q in block_c.faq.questions:
        hits += _find_todo_hits(f"faq:{q.question}", q.answer)
    for section in block_c.baseline_sections:
        hits += _find_todo_hits(f"baseline:{section.section_type}", section.text)
    return hits
