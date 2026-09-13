"""
fspe_aio_metrics.py — код-метрики Часть 9.12 (FSPE) / 9.13 (AIO): CC.1, AIO.2,
AIO.3, GSC.1, FSM.1. Полностью countable (ТЗ 2.5) — сравнение долей с порогами,
не вопрос к модели.

Из 9 метрик Части 9 здесь реализованы 5 — те, для которых у пайплайна есть
реальные данные без новой инфраструктуры. Остальные 4 ОСОЗНАННО не реализованы
(см. вызывающий код aggregator.py и итоговый отчёт пользователю):
  FSP.1 — требует полной методологии FSPE 9.1-9.4 (морфо-кластеризация под
          формулы F1-F9 с тегированием каждого пассажа своей формулой) — это
          отдельная, ещё не построенная подсистема Block B/C, не просто метрика.
  AIO.1 — требует live CTR, сегментированного по наличию AIO в выдаче
          (GSC не отдаёт такой срез напрямую, нужна ручная разметка выдачи) —
          данных нет категорически.
  AIO.4 — требует инвентаризацию СТРАНИЦ ДОМЕНА по теме — вне периметра
          пайплайна одной страницы.
  AIO.5 — требует граф внутренних ссылок сайта — тоже вне периметра.

CC.1:  главные факты страницы (block_e.consensus_check.rows), совпадающие с
       консенсусом БОЛЬШИНСТВА конкурентов = verdict FULL_CONSENSUS буквально
       (PARTIAL_CONSENSUS по своему названию — не большинство, поэтому не
       засчитывается как compliant; это осознанный, а не дефолтный выбор).
AIO.2: PAA-вопросы (A.4, PaaQuestionRow.target_h2_or_faq) с назначенным
       заголовком, который реально существует в финальном Skeleton/FAQ.
AIO.3: доля пассажей ("chunk" = один Block C Passage), у которых в первых 50
       словах есть число (block_c/counters.has_number) И маркер ссылки на
       источник/регулятора (эвристический keyword-список, не NER).
GSC.1: доля вершин A.7 с n_queries>=3 ("группа GSC"), чей primary_h2 реально
       покрыт content-заголовком финального Skeleton.
FSM.1: FS Mirror Coverage (9.5c/9.12) = (FS-зеркал в тексте) / (FS в выгрузке).
       Каждая строка A.13 (featured_snippet_rows, is_featured=True из SERP)
       сопоставляется с H2 финального Skeleton эвристикой пересечения слов
       (тот же паттерн, что bold_anchor_checklist.match_family_to_heading, но
       по query+snippet_text вместо parent_phrase — своя копия, т.к. форма
       входа другая). "Зеркало найдено" — упрощённая проверка одного из трёх
       условий правила 9.5c ("SA начинается с существительного/бренда, число
       в первых 100 символах, длина 220-360 символов"): здесь проверяется
       только наличие числа в начале пассажа (тот же has_number-эвристика,
       что и AIO.3) — начало-с-существительного требует POS-тэггера (тот же
       пробел, что vertex_audit.py OK_PRIMARY_MORPH), длина не проверяется,
       т.к. Block C Passage не хранит отдельно SA-блок от остального текста
       H2. Явно упрощённый прокси, не полная проверка анатомии SA.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from agents.block_c import counters as block_c_counters
from schemas import block_e as E

_SOURCE_REFERENCE_KEYWORDS = (
    "официальн", "регулятор", "лицензи", "цб рф", "центробанк", "фнс",
    "закон №", "согласно правилам", "по данным", "правила бк", "оператор",
)
_SOURCE_REFERENCE_RE = re.compile("|".join(re.escape(k) for k in _SOURCE_REFERENCE_KEYWORDS), re.IGNORECASE)

_FIRST_N_WORDS = 50
_FS_WORD_RE = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)
_FS_MIRROR_HEAD_CHARS = 100  # правило 9.5c буквально: "число в первых 100 символах"


@dataclass(frozen=True)
class MetricResult:
    metric_id: str
    value: float | None  # None = недостаточно данных для расчёта
    norm: float
    passed: bool | None  # None = норма неприменима (напр. GSC.1 вне pillar/hub)
    notes: str | None = None


def _first_n_words(text: str, n: int) -> str:
    return " ".join(text.split()[:n])


def compute_cc1(consensus_rows: list) -> MetricResult:
    """9.12 CC.1 — Consensus Compliance, норма >=0.80."""
    if not consensus_rows:
        return MetricResult(metric_id="CC.1", value=None, norm=0.80, passed=None, notes="Нет ключевых фактов для consensus check")
    compliant = sum(1 for r in consensus_rows if r.verdict == E.ConsensusVerdict.FULL_CONSENSUS)
    value = round(compliant / len(consensus_rows), 2)
    return MetricResult(metric_id="CC.1", value=value, norm=0.80, passed=value >= 0.80)


def compute_aio2(paa_rows: list[dict], skeleton_headings: list[str], faq_questions: list[str]) -> MetricResult:
    """9.13 AIO.2 — Sub-question Coverage, норма >=0.80."""
    if not paa_rows:
        return MetricResult(metric_id="AIO.2", value=None, norm=0.80, passed=None, notes="A.4 PAA-map недоступна")
    coverage_targets = {h.lower() for h in skeleton_headings} | {q.lower() for q in faq_questions}
    covered = 0
    for row in paa_rows:
        target = row.get("target_h2_or_faq") if isinstance(row, dict) else None
        if target and target.lower() in coverage_targets:
            covered += 1
    value = round(covered / len(paa_rows), 2)
    return MetricResult(metric_id="AIO.2", value=value, norm=0.80, passed=value >= 0.80)


def compute_aio3(chunk_texts: list[str], *, is_ymyl: bool) -> MetricResult:
    """9.13 AIO.3 — Grounding Readiness Score, норма >=0.80 YMYL / >=0.60 общая."""
    norm = 0.80 if is_ymyl else 0.60
    if not chunk_texts:
        return MetricResult(metric_id="AIO.3", value=None, norm=norm, passed=None, notes="Нет пассажей (chunks) для проверки")
    ready = 0
    for text in chunk_texts:
        head = _first_n_words(text, _FIRST_N_WORDS)
        if block_c_counters.has_number(head) and _SOURCE_REFERENCE_RE.search(head):
            ready += 1
    value = round(ready / len(chunk_texts), 2)
    return MetricResult(metric_id="AIO.3", value=value, norm=norm, passed=value >= norm)


def compute_gsc1(vertices: list[dict], content_headings: list[str], *, applicable: bool) -> MetricResult:
    """
    9.12 GSC.1 — GSC Cluster Coverage, норма >=0.70. Буквально норма привязана
    к "широким pillar-страницам" — applicable=False (напр. niche-страница)
    даёт informational value без вердикта passed (None), а не ложный fail.
    """
    groups = [v for v in vertices if isinstance(v, dict) and v.get("n_queries", 0) >= 3]
    if not groups:
        return MetricResult(metric_id="GSC.1", value=None, norm=0.70, passed=None, notes="Нет вершин с n_queries>=3")
    headings_lower = {h.lower() for h in content_headings}
    covered = sum(1 for v in groups if str(v.get("primary_h2", "")).lower() in headings_lower)
    value = round(covered / len(groups), 2)
    passed = (value >= 0.70) if applicable else None
    return MetricResult(metric_id="GSC.1", value=value, norm=0.70, passed=passed)


def _fs_tokenize(text: str) -> set[str]:
    return set(_FS_WORD_RE.findall(text.lower()))


def match_fs_to_heading(fs_row: dict, content_rows: list[dict]) -> dict | None:
    """
    Сопоставление одного FS (A.13) с H2 финального Skeleton — то же слово-
    пересечение, что bold_anchor_checklist.match_family_to_heading, здесь по
    query+snippet_text FS-строки против heading+axis_keywords каждого H2
    (собственная копия эвристики: форма входа другая — FeaturedSnippetRow, не
    BoldFamilyRow). Ничья не разрешается специально (bold_anchor использует
    fs_adjusted как тайбрейкер — у FS такого веса нет), побеждает первый по
    порядку content_rows.
    """
    target_words = _fs_tokenize(fs_row.get("query", "")) | _fs_tokenize(fs_row.get("snippet_text", ""))
    best: dict | None = None
    best_score = 0
    for row in content_rows:
        row_words = _fs_tokenize(row.get("heading", "")) | {w.lower() for w in row.get("axis_keywords", [])}
        score = len(row_words & target_words)
        if score > best_score:
            best_score = score
            best = row
    return best if best_score > 0 else None


def _has_fs_mirror(passage_text: str) -> bool:
    """
    Упрощённая проверка "SA-зеркало есть" (см. докстринг модуля про сужение
    полной анатомии правила 9.5c до одного countable условия из трёх).
    """
    head = passage_text[:_FS_MIRROR_HEAD_CHARS]
    return block_c_counters.has_number(head)


def compute_fsm1(fs_rows: list[dict], content_rows: list[dict], passage_texts_by_heading: dict[str, str]) -> MetricResult:
    """
    9.12 FSM.1 — FS Mirror Coverage, норма >=1.00 (буквально "каждый FS в
    выгрузке имеет зеркало"). content_rows: [{"heading": str, "axis_keywords":
    list[str]}, ...] — тот же формат, что bold_anchor_checklist принимает.
    """
    if not fs_rows:
        return MetricResult(metric_id="FSM.1", value=None, norm=1.00, passed=None, notes="A.13 недоступна или пуста (нет FS в SERP-выгрузке)")
    if not content_rows:
        return MetricResult(metric_id="FSM.1", value=0.0, norm=1.00, passed=False, notes="Skeleton пуст — не с чем сопоставлять FS")
    mirrored = 0
    for fs_row in fs_rows:
        heading_row = match_fs_to_heading(fs_row, content_rows)
        if heading_row is None:
            continue
        passage_text = passage_texts_by_heading.get(heading_row["heading"], "")
        if passage_text and _has_fs_mirror(passage_text):
            mirrored += 1
    value = round(mirrored / len(fs_rows), 2)
    return MetricResult(metric_id="FSM.1", value=value, norm=1.00, passed=value >= 1.00)
