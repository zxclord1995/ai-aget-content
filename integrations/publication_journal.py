"""
publication_journal.py — versioning-журнал ПУБЛИКАЦИЙ (Этап 8 ТЗ), не путать с
orchestrator/journal.py (тот журналирует переходы гейтов A->B->C->D->E внутри
одного прогона до публикации). Этот журнал — история РЕВИЗИЙ уже опубликованной
страницы во времени: когда опубликована, была ли ревизия significant (правило
4.4, integrations/significant_update.py) и что изменилось — именно то, что
правило 5.1c называет "journal для significant update: при ревизии страницы
через 90 дней понятно, что и где менялось."

Тот же dual-backend паттерн, что orchestrator/journal.py: InMemory для тестов,
Postgres по DDL из orchestrator/schema.sql (таблица page_publications) — НЕ
прогнан против живого сервера в этой среде (см. докстринг orchestrator/journal.py
для деталей ограничения).
"""

from __future__ import annotations

import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Protocol

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pydantic import BaseModel, ConfigDict, Field


class PublicationRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int | None = None
    page_slug: str
    revision: int
    cms_page_id: str | None = None
    url: str | None = None
    is_significant_update: bool = False
    change_summary: str = ""
    published_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class PublicationJournal(Protocol):
    def record(self, entry: PublicationRecord) -> PublicationRecord: ...
    def history(self, page_slug: str) -> list[PublicationRecord]: ...
    def last_significant_update(self, page_slug: str) -> date | None: ...


class InMemoryPublicationJournal:
    def __init__(self) -> None:
        self._records: list[PublicationRecord] = []
        self._next_id = 1

    def record(self, entry: PublicationRecord) -> PublicationRecord:
        stored = entry.model_copy(update={"id": self._next_id})
        self._next_id += 1
        self._records.append(stored)
        return stored

    def history(self, page_slug: str) -> list[PublicationRecord]:
        return [r for r in self._records if r.page_slug == page_slug]

    def last_significant_update(self, page_slug: str) -> date | None:
        significant = [r for r in self.history(page_slug) if r.is_significant_update]
        if not significant:
            return None
        return max(significant, key=lambda r: r.published_at).published_at.date()


class PostgresPublicationJournal:
    """Постгрес-бэкенд по DDL из orchestrator/schema.sql (page_publications). НЕ прогнан вживую."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def _connect(self):
        import psycopg2

        return psycopg2.connect(self._dsn)

    def record(self, entry: PublicationRecord) -> PublicationRecord:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO page_publications
                    (page_slug, revision, cms_page_id, url, is_significant_update, change_summary, published_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    entry.page_slug, entry.revision, entry.cms_page_id, entry.url,
                    entry.is_significant_update, entry.change_summary, entry.published_at,
                ),
            )
            row = cur.fetchone()
        return entry.model_copy(update={"id": row[0]})

    def history(self, page_slug: str) -> list[PublicationRecord]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, page_slug, revision, cms_page_id, url, is_significant_update, change_summary, published_at
                FROM page_publications WHERE page_slug = %s ORDER BY published_at ASC
                """,
                (page_slug,),
            )
            rows = cur.fetchall()
        return [
            PublicationRecord(
                id=r[0], page_slug=r[1], revision=r[2], cms_page_id=r[3], url=r[4],
                is_significant_update=r[5], change_summary=r[6], published_at=r[7],
            )
            for r in rows
        ]

    def last_significant_update(self, page_slug: str) -> date | None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT published_at FROM page_publications
                WHERE page_slug = %s AND is_significant_update = true
                ORDER BY published_at DESC LIMIT 1
                """,
                (page_slug,),
            )
            row = cur.fetchone()
        return row[0].date() if row else None
