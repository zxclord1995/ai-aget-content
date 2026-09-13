"""
human_review/queue.py — очередь Human Gate (ТЗ раздел 7 + правило 9.6b). Точечная
очередь на КОНКРЕТНЫЙ факт высокого риска (ConsensusCheckRow с risk_level=HIGH,
verified=False), не на всю страницу — ТЗ раздел 7: "Не проектировать как ревью
всего текста вручную — это обесценивает автоматизацию остальных блоков."

Заполняется из block_e.human_gate.blocking_fact_refs, когда gate_e_to_publish
возвращает BLOCKED_HUMAN_REVIEW (см. integrations/publish_pipeline.py). Ревьюер
(человек — партнёрский менеджер/юрист/эксперт ниши, по формулировке правила 9.6b)
резолвит записи через resolve(); resolve() НЕ пишет обратно в block_e.json сам —
вызывающий код обязан заново собрать ConsensusCheckRow.verified=True и перезапустить
gate_e_to_publish, иначе решение ревьюера потеряется при следующей ревизии.

Дублирует dual-backend паттерн orchestrator/journal.py: InMemory для тестов,
Postgres по DDL из orchestrator/schema.sql (human_review_queue) — НЕ прогнан
вживую (см. докстринг orchestrator/journal.py).

human_review/ui/ (веб-интерфейс или Slack-интеграция ревьюера, упомянутые в ТЗ
раздел 4) НЕ реализованы на этом этапе — оба варианта требуют внешних решений
(фреймворк UI / Slack workspace + токен), которых нет в этой среде. Очередь ниже
даёт полный программный API; подключить к ней конкретный UI — отдельная задача.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pydantic import BaseModel, ConfigDict, Field


class ReviewStatus:
    PENDING_VERIFICATION = "pending_verification"
    VERIFIED = "verified"
    REJECTED = "rejected"


class ReviewItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int | None = None
    page_slug: str
    revision: int
    fact: str
    action_required: str
    status: str = ReviewStatus.PENDING_VERIFICATION
    reviewer: str | None = None
    resolved_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class HumanReviewQueue(Protocol):
    def enqueue(self, item: ReviewItem) -> ReviewItem: ...
    def pending(self) -> list[ReviewItem]: ...
    def resolve(self, item_id: int, *, reviewer: str, approved: bool) -> ReviewItem: ...


class InMemoryHumanReviewQueue:
    def __init__(self) -> None:
        self._items: dict[int, ReviewItem] = {}
        self._next_id = 1

    def enqueue(self, item: ReviewItem) -> ReviewItem:
        stored = item.model_copy(update={"id": self._next_id})
        self._items[self._next_id] = stored
        self._next_id += 1
        return stored

    def pending(self) -> list[ReviewItem]:
        return [i for i in self._items.values() if i.status == ReviewStatus.PENDING_VERIFICATION]

    def resolve(self, item_id: int, *, reviewer: str, approved: bool) -> ReviewItem:
        if item_id not in self._items:
            raise KeyError(f"Нет элемента очереди с id={item_id}")
        updated = self._items[item_id].model_copy(update={
            "status": ReviewStatus.VERIFIED if approved else ReviewStatus.REJECTED,
            "reviewer": reviewer, "resolved_at": datetime.now(timezone.utc),
        })
        self._items[item_id] = updated
        return updated


class FileHumanReviewQueue:
    """
    Диск-бэкенд (JSON-файл, обычно <project_dir>/checkpoints/human_review_queue.json)
    — нужен, чтобы решение ревьюера переживало перезапуск процесса (ревьюер может
    решить факт часы спустя после того, как run_pipeline.py уже завершился с
    ready_blocked). Postgres-вариант ниже не прогнан вживую — см. докстрин модуля.

    ВАЖНО (как и у InMemory/Postgres-версий выше): resolve() сам не пишет обратно
    в block_e.json — вызывающий код (scripts/run_pipeline.py) обязан заново
    собрать ConsensusCheckRow.verified=True и перезапустить gate_e_to_publish.
    """

    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    def _read_all(self) -> dict[int, ReviewItem]:
        if not self._path.exists():
            return {}
        raw = json.loads(self._path.read_text(encoding="utf-8"))
        return {int(k): ReviewItem.model_validate(v) for k, v in raw.items()}

    def _write_all(self, items: dict[int, ReviewItem]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        raw = {str(k): json.loads(v.model_dump_json()) for k, v in items.items()}
        self._path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")

    def enqueue(self, item: ReviewItem) -> ReviewItem:
        items = self._read_all()
        next_id = (max(items.keys()) + 1) if items else 1
        stored = item.model_copy(update={"id": next_id})
        items[next_id] = stored
        self._write_all(items)
        return stored

    def pending(self) -> list[ReviewItem]:
        return [i for i in self._read_all().values() if i.status == ReviewStatus.PENDING_VERIFICATION]

    def resolve(self, item_id: int, *, reviewer: str, approved: bool) -> ReviewItem:
        items = self._read_all()
        if item_id not in items:
            raise KeyError(f"Нет элемента очереди с id={item_id}")
        updated = items[item_id].model_copy(update={
            "status": ReviewStatus.VERIFIED if approved else ReviewStatus.REJECTED,
            "reviewer": reviewer, "resolved_at": datetime.now(timezone.utc),
        })
        items[item_id] = updated
        self._write_all(items)
        return updated


class PostgresHumanReviewQueue:
    """Постгрес-бэкенд по DDL из orchestrator/schema.sql (human_review_queue). НЕ прогнан вживую."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def _connect(self):
        import psycopg2

        return psycopg2.connect(self._dsn)

    def enqueue(self, item: ReviewItem) -> ReviewItem:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO human_review_queue (page_slug, revision, fact, action_required, status, created_at)
                VALUES (%s, %s, %s, %s, %s, %s) RETURNING id
                """,
                (item.page_slug, item.revision, item.fact, item.action_required, item.status, item.created_at),
            )
            row = cur.fetchone()
        return item.model_copy(update={"id": row[0]})

    def pending(self) -> list[ReviewItem]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, page_slug, revision, fact, action_required, status, reviewer, resolved_at, created_at
                FROM human_review_queue WHERE status = %s ORDER BY created_at ASC
                """,
                (ReviewStatus.PENDING_VERIFICATION,),
            )
            rows = cur.fetchall()
        return [self._row_to_item(r) for r in rows]

    def resolve(self, item_id: int, *, reviewer: str, approved: bool) -> ReviewItem:
        status = ReviewStatus.VERIFIED if approved else ReviewStatus.REJECTED
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE human_review_queue SET status = %s, reviewer = %s, resolved_at = now()
                WHERE id = %s
                RETURNING id, page_slug, revision, fact, action_required, status, reviewer, resolved_at, created_at
                """,
                (status, reviewer, item_id),
            )
            row = cur.fetchone()
        if row is None:
            raise KeyError(f"Нет элемента очереди с id={item_id}")
        return self._row_to_item(row)

    @staticmethod
    def _row_to_item(row: tuple) -> ReviewItem:
        (id_, page_slug, revision, fact, action_required, status, reviewer, resolved_at, created_at) = row
        return ReviewItem(
            id=id_, page_slug=page_slug, revision=revision, fact=fact, action_required=action_required,
            status=status, reviewer=reviewer, resolved_at=resolved_at, created_at=created_at,
        )
