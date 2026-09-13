"""
Журнал переходов между блоками пайплайна (ТЗ Этап 2: "журнал переходов в Postgres").

Один TransitionRecord = один вызов гейта + принятое по нему retry-решение. Это и есть
journal для significant update, о котором говорит правило 5.1c: "при ревизии страницы
через 90 дней понятно, что и где менялось" — история page_slug читается целиком через
`history()`.

Два бэкенда за одним протоколом (TransitionJournal):
  - InMemoryTransitionJournal — для тестов и локального запуска FSM без БД.
  - PostgresTransitionJournal — целевой бэкенд по рекомендации ТЗ раздела 3.
    ВАЖНО: в этой среде нет доступного Postgres-сервера (проверено — нет psql/docker/
    запущенного процесса на 5432), поэтому PostgresTransitionJournal написан по DDL
    из schema.sql, но НЕ был прогнан против живой базы. Перед использованием в проде
    нужно накатить schema.sql и хотя бы раз прогнать test_orchestrator.py-подобный
    сценарий против реального DSN.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pydantic import BaseModel, ConfigDict, Field

from schemas.common import GateStatus, PipelineBlock
from orchestrator.retry_policy import RetryDecision

SCHEMA_SQL_PATH = Path(__file__).resolve().parent / "schema.sql"


class TransitionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int | None = None
    page_slug: str
    from_block: PipelineBlock
    to_block: PipelineBlock | None = Field(
        None, description="None для ESCALATE/HUMAN_REVIEW — пайплайн остаётся на from_block"
    )
    gate_name: str
    gate_status: GateStatus
    retry_decision: RetryDecision
    attempt_number: int = 0
    reason: str
    warnings: list[str] = Field(default_factory=list)
    artifact_revision: int
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class TransitionJournal(Protocol):
    def record(self, entry: TransitionRecord) -> TransitionRecord: ...
    def history(self, page_slug: str) -> list[TransitionRecord]: ...


class InMemoryTransitionJournal:
    """Для тестов/локальных прогонов FSM без БД."""

    def __init__(self) -> None:
        self._records: list[TransitionRecord] = []
        self._next_id = 1

    def record(self, entry: TransitionRecord) -> TransitionRecord:
        stored = entry.model_copy(update={"id": self._next_id})
        self._next_id += 1
        self._records.append(stored)
        return stored

    def history(self, page_slug: str) -> list[TransitionRecord]:
        return [r for r in self._records if r.page_slug == page_slug]


class FileTransitionJournal:
    """
    Диск-бэкенд: одна JSON-строка на TransitionRecord, append-only, в один файл
    (обычно <project_dir>/checkpoints/state_machine/transitions.jsonl). Даёт
    реальный аудит-трейл между процессами (ретраи/human-review, растянутые на
    несколько запусков run_pipeline.py) без Postgres — см. докстрин модуля про то,
    что PostgresTransitionJournal не прогнан вживую в этой среде.
    """

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._next_id = self._infer_next_id()

    def _infer_next_id(self) -> int:
        if not self._path.exists():
            return 1
        max_id = 0
        for line in self._path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            max_id = max(max_id, json.loads(line).get("id", 0))
        return max_id + 1

    def record(self, entry: TransitionRecord) -> TransitionRecord:
        stored = entry.model_copy(update={"id": self._next_id})
        self._next_id += 1
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as f:
            f.write(stored.model_dump_json() + "\n")
        return stored

    def history(self, page_slug: str) -> list[TransitionRecord]:
        if not self._path.exists():
            return []
        records = []
        for line in self._path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            record = TransitionRecord.model_validate_json(line)
            if record.page_slug == page_slug:
                records.append(record)
        return records


class PostgresTransitionJournal:
    """
    Постгрес-бэкенд по DDL из schema.sql (таблица pipeline_transitions).
    НЕ прогнан против живого сервера в этой среде — см. докстринг модуля.
    """

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def _connect(self):
        import psycopg2  # локальный импорт: не тянуть psycopg2 туда, где не нужен Postgres

        return psycopg2.connect(self._dsn)

    def record(self, entry: TransitionRecord) -> TransitionRecord:
        import psycopg2.extras

        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO pipeline_transitions
                    (page_slug, from_block, to_block, gate_name, gate_status,
                     retry_decision, attempt_number, reason, warnings, artifact_revision, occurred_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    entry.page_slug,
                    entry.from_block.value,
                    entry.to_block.value if entry.to_block else None,
                    entry.gate_name,
                    entry.gate_status.value,
                    entry.retry_decision.value,
                    entry.attempt_number,
                    entry.reason,
                    psycopg2.extras.Json(entry.warnings),
                    entry.artifact_revision,
                    entry.occurred_at,
                ),
            )
            row = cur.fetchone()
        return entry.model_copy(update={"id": row[0]})

    def history(self, page_slug: str) -> list[TransitionRecord]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, page_slug, from_block, to_block, gate_name, gate_status,
                       retry_decision, attempt_number, reason, warnings, artifact_revision, occurred_at
                FROM pipeline_transitions
                WHERE page_slug = %s
                ORDER BY occurred_at ASC
                """,
                (page_slug,),
            )
            rows = cur.fetchall()
        return [self._row_to_record(row) for row in rows]

    @staticmethod
    def _row_to_record(row: tuple) -> TransitionRecord:
        (
            id_, page_slug, from_block, to_block, gate_name, gate_status,
            retry_decision, attempt_number, reason, warnings, artifact_revision, occurred_at,
        ) = row
        return TransitionRecord(
            id=id_,
            page_slug=page_slug,
            from_block=PipelineBlock(from_block),
            to_block=PipelineBlock(to_block) if to_block else None,
            gate_name=gate_name,
            gate_status=GateStatus(gate_status),
            retry_decision=RetryDecision(retry_decision),
            attempt_number=attempt_number,
            reason=reason,
            warnings=list(warnings) if warnings else [],
            artifact_revision=artifact_revision,
            occurred_at=occurred_at,
        )
