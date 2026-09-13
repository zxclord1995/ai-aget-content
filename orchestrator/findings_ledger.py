"""
findings_ledger.py — открытый реестр находок для человеко-принятых решений по
проекту: что осталось непройденным на гейте/аудите и ПОЧЕМУ решили не чинить
сейчас (или как именно почитили). Не заменяет TransitionJournal (journal.py —
машинный лог каждого вызова гейта, для ревизии "что менялось") — это ручной,
читаемый людьми реестр решений уровня "приняли 89% verified триплетов и
остановились", "рулу 4.1f (цитатные группы) не гонимся дальше на этом проекте".

Живёт как один findings.json на проект (projects/<slug>/findings.json), не в
Postgres — маленький артефакт для чтения глазами при ревизии страницы, не
таблица для запросов.

Обязательное правило (не конвенция — enforced кодом, ValidationError/ValueError):
находку нельзя закрыть статусом ACCEPTED без непустого resolution_reason.
"Тихо приняли и забыли" — не разрешённое состояние.

Пример на реальном кейсе этой сессии (Winline, rule 4.1f систематически не
проходит на betboom/legalbet.uk/Winline — решение "не гоняться" было устным,
только в чате):

    ledger = load_ledger(path, page_slug="/bonus/sets/vse-promokodi-winline/")
    ledger = add_finding(
        ledger, id="4.1f-citation-groups-partial", block="C", category="citation_groups",
        severity=FindingSeverity.P2,
        summary="Не все цитатные группы набрали min_required_occurrences",
    )
    ledger = resolve_finding(
        ledger, id="4.1f-citation-groups-partial", status=FindingStatus.ACCEPTED,
        resolution_reason="Гонка за 100% на этом правиле уже занимала лишние раунды "
                           "на предыдущих проектах (betboom v5) без пропорционального "
                           "выигрыша в качестве — решение пользователя не чинить дальше.",
    )
    save_ledger(ledger, path)
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pydantic import BaseModel, ConfigDict, Field, model_validator


class FindingSeverity(str, Enum):
    P0 = "P0"  # блокирует публикацию (гейт FAILED/BLOCKED_HUMAN_REVIEW)
    P1 = "P1"  # не блокирует гейт-код, но требует решения человека до публикации
    P2 = "P2"  # известный, осознанно принятый недостаток (recurring gap)


class FindingStatus(str, Enum):
    OPEN = "open"
    FIXED = "fixed"
    ACCEPTED = "accepted"  # осознанно не чиним — обязателен resolution_reason


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    block: str = Field(..., description="'A'..'E' — какой блок пайплайна нашёл проблему")
    category: str = Field(..., description="напр. 'hallucination_audit', 'citation_groups', 'gate_c_to_d'")
    severity: FindingSeverity
    summary: str
    status: FindingStatus = FindingStatus.OPEN
    resolution_reason: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    resolved_at: datetime | None = None

    @model_validator(mode="after")
    def _accepted_requires_reason(self) -> "Finding":
        if self.status == FindingStatus.ACCEPTED and not (self.resolution_reason and self.resolution_reason.strip()):
            raise ValueError(f"Finding {self.id!r}: status=ACCEPTED требует непустого resolution_reason")
        return self


class FindingsLedger(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page_slug: str
    findings: list[Finding] = Field(default_factory=list)


def load_ledger(path: Path, *, page_slug: str) -> FindingsLedger:
    if not path.exists():
        return FindingsLedger(page_slug=page_slug)
    return FindingsLedger.model_validate_json(path.read_text(encoding="utf-8"))


def save_ledger(ledger: FindingsLedger, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(ledger.model_dump_json(indent=2), encoding="utf-8")


def add_finding(
    ledger: FindingsLedger, *, id: str, block: str, category: str, severity: FindingSeverity, summary: str,
) -> FindingsLedger:
    if any(f.id == id for f in ledger.findings):
        raise ValueError(f"Finding с id={id!r} уже существует в реестре {ledger.page_slug!r}")
    new_finding = Finding(id=id, block=block, category=category, severity=severity, summary=summary)
    return ledger.model_copy(update={"findings": [*ledger.findings, new_finding]})


def resolve_finding(
    ledger: FindingsLedger, *, id: str, status: FindingStatus, resolution_reason: str | None = None,
) -> FindingsLedger:
    if status == FindingStatus.OPEN:
        raise ValueError("resolve_finding: нельзя резолвить обратно в OPEN — это состояние по умолчанию у add_finding")
    if status == FindingStatus.ACCEPTED and not (resolution_reason and resolution_reason.strip()):
        raise ValueError("resolve_finding: status=ACCEPTED требует непустого resolution_reason")

    updated: list[Finding] = []
    found = False
    for f in ledger.findings:
        if f.id == id:
            found = True
            f = f.model_copy(update={
                "status": status,
                "resolution_reason": resolution_reason,
                "resolved_at": datetime.now(timezone.utc),
            })
        updated.append(f)
    if not found:
        raise KeyError(f"Finding с id={id!r} не найден в реестре {ledger.page_slug!r}")
    return ledger.model_copy(update={"findings": updated})


def open_blocking_findings(ledger: FindingsLedger) -> list[Finding]:
    """P0, ещё не FIXED/ACCEPTED — кандидат на проверку перед гейтом E->publish
    (пайплайн сегодня это не вызывает автоматически — публикационный гейт живёт в
    agents/block_e/pipeline.py и не знает про findings_ledger; это осознанно
    отдельная, ручная точка входа, не встроенная блокировка, чтобы не плодить
    ещё один источник правды внутри gate_e_to_publish без явного решения
    интегрировать её именно там)."""
    return [f for f in ledger.findings if f.severity == FindingSeverity.P0 and f.status == FindingStatus.OPEN]
