"""
monitoring_journal.py — versioning-журнал СНАПШОТОВ пост-публикационного
мониторинга (правило 5.3, Этап "D" бэклога). Тот же dual-backend паттерн, что
publication_journal.py: InMemory для тестов, Postgres по DDL из
orchestrator/schema.sql (таблица monitoring_snapshots) — НЕ прогнан против
живого сервера в этой среде (см. докстринг orchestrator/journal.py).

Хранит результат каждого evaluate_monitoring_snapshot() (post_publication_
monitor.py) во времени — чтобы можно было построить историю strength_score
страницы и увидеть, когда она вошла в top-K / когда нужен был re-rank.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pydantic import BaseModel, ConfigDict, Field

from integrations.post_publication_monitor import MonitoringPhase, MonitoringVerdict, RecommendedAction


class MonitoringSnapshotRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int | None = None
    page_slug: str
    snapshot_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    phase: MonitoringPhase
    healthy: bool
    days_since_publication: int
    total_impressions: int
    weighted_avg_position: float | None = None
    strength_score: int
    revision_due: bool
    recommended_actions: list[RecommendedAction] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)

    @classmethod
    def from_verdict(cls, *, page_slug: str, verdict: MonitoringVerdict) -> "MonitoringSnapshotRecord":
        return cls(
            page_slug=page_slug, phase=verdict.phase, healthy=verdict.healthy,
            days_since_publication=verdict.days_since_publication, total_impressions=verdict.total_impressions,
            weighted_avg_position=verdict.weighted_avg_position, strength_score=verdict.strength_score,
            revision_due=verdict.revision_due, recommended_actions=verdict.recommended_actions,
            reasons=verdict.reasons,
        )


class MonitoringJournal(Protocol):
    def record(self, entry: MonitoringSnapshotRecord) -> MonitoringSnapshotRecord: ...
    def history(self, page_slug: str) -> list[MonitoringSnapshotRecord]: ...
    def latest(self, page_slug: str) -> MonitoringSnapshotRecord | None: ...


class InMemoryMonitoringJournal:
    def __init__(self) -> None:
        self._records: list[MonitoringSnapshotRecord] = []
        self._next_id = 1

    def record(self, entry: MonitoringSnapshotRecord) -> MonitoringSnapshotRecord:
        stored = entry.model_copy(update={"id": self._next_id})
        self._next_id += 1
        self._records.append(stored)
        return stored

    def history(self, page_slug: str) -> list[MonitoringSnapshotRecord]:
        return sorted((r for r in self._records if r.page_slug == page_slug), key=lambda r: r.snapshot_at)

    def latest(self, page_slug: str) -> MonitoringSnapshotRecord | None:
        history = self.history(page_slug)
        return history[-1] if history else None


class PostgresMonitoringJournal:
    """Постгрес-бэкенд по DDL из orchestrator/schema.sql (monitoring_snapshots). НЕ прогнан вживую."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def _connect(self):
        import psycopg2

        return psycopg2.connect(self._dsn)

    def record(self, entry: MonitoringSnapshotRecord) -> MonitoringSnapshotRecord:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO monitoring_snapshots
                    (page_slug, snapshot_at, phase, days_since_publication, total_impressions, avg_position,
                     strength_score, healthy, revision_due, recommended_actions, reasons)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    entry.page_slug, entry.snapshot_at, entry.phase.value, entry.days_since_publication,
                    entry.total_impressions, entry.weighted_avg_position, entry.strength_score, entry.healthy,
                    entry.revision_due, [a.value for a in entry.recommended_actions], entry.reasons,
                ),
            )
            row = cur.fetchone()
        return entry.model_copy(update={"id": row[0]})

    def history(self, page_slug: str) -> list[MonitoringSnapshotRecord]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, page_slug, snapshot_at, phase, days_since_publication, total_impressions, avg_position,
                       strength_score, healthy, revision_due, recommended_actions, reasons
                FROM monitoring_snapshots WHERE page_slug = %s ORDER BY snapshot_at ASC
                """,
                (page_slug,),
            )
            rows = cur.fetchall()
        return [
            MonitoringSnapshotRecord(
                id=r[0], page_slug=r[1], snapshot_at=r[2], phase=MonitoringPhase(r[3]),
                days_since_publication=r[4], total_impressions=r[5], weighted_avg_position=r[6],
                strength_score=r[7], healthy=r[8], revision_due=r[9],
                recommended_actions=[RecommendedAction(a) for a in (r[10] or [])], reasons=list(r[11] or []),
            )
            for r in rows
        ]

    def latest(self, page_slug: str) -> MonitoringSnapshotRecord | None:
        history = self.history(page_slug)
        return history[-1] if history else None
