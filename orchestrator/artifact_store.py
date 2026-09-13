"""
Версionированное хранилище артефактов block_a.json..block_e.json (ТЗ раздел 3:
"Хранилище артефактов: Postgres (JSONB) + S3/blob для .xlsx/.docx экспорта" — здесь
только JSONB-часть; экспорт в xlsx/docx — Этап 8 ТЗ, вне скоупа оркестратора-скелета).

Артефакты хранятся как обычный dict (результат Block*Artifact.model_dump(mode="json")),
а не как сами Pydantic-объекты — стор не должен знать про 5 разных типов артефактов,
это ответственность state_machine.py на границе (десериализует обратно в нужный
Block*Artifact при чтении).

Как и journal.py — два бэкенда за одним протоколом (ArtifactStore):
  - InMemoryArtifactStore — для тестов/локального запуска.
  - PostgresArtifactStore — целевой бэкенд, НЕ прогнан против живого сервера
    в этой среде (нет доступного Postgres). DDL — orchestrator/schema.sql.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from schemas.common import PipelineBlock


class ArtifactStore(Protocol):
    def save(self, page_slug: str, block: PipelineBlock, revision: int, data: dict) -> None: ...

    def load(self, page_slug: str, block: PipelineBlock, revision: int) -> dict | None: ...

    def latest_revision(self, page_slug: str, block: PipelineBlock) -> int | None: ...

    def load_latest(self, page_slug: str, block: PipelineBlock) -> dict | None: ...


class InMemoryArtifactStore:
    def __init__(self) -> None:
        self._data: dict[tuple[str, PipelineBlock, int], dict] = {}

    def save(self, page_slug: str, block: PipelineBlock, revision: int, data: dict) -> None:
        self._data[(page_slug, block, revision)] = data

    def load(self, page_slug: str, block: PipelineBlock, revision: int) -> dict | None:
        return self._data.get((page_slug, block, revision))

    def latest_revision(self, page_slug: str, block: PipelineBlock) -> int | None:
        revisions = [r for (p, b, r) in self._data if p == page_slug and b == block]
        return max(revisions) if revisions else None

    def load_latest(self, page_slug: str, block: PipelineBlock) -> dict | None:
        rev = self.latest_revision(page_slug, block)
        if rev is None:
            return None
        return self.load(page_slug, block, rev)


class PostgresArtifactStore:
    """
    Бэкенд по DDL из schema.sql (таблица pipeline_artifacts, JSONB).
    НЕ прогнан против живого сервера в этой среде — см. докстринг модуля/journal.py.
    """

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def _connect(self):
        import psycopg2

        return psycopg2.connect(self._dsn)

    def save(self, page_slug: str, block: PipelineBlock, revision: int, data: dict) -> None:
        import psycopg2.extras

        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO pipeline_artifacts (page_slug, block, revision, data)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (page_slug, block, revision)
                DO UPDATE SET data = EXCLUDED.data
                """,
                (page_slug, block.value, revision, psycopg2.extras.Json(data)),
            )

    def load(self, page_slug: str, block: PipelineBlock, revision: int) -> dict | None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT data FROM pipeline_artifacts WHERE page_slug=%s AND block=%s AND revision=%s",
                (page_slug, block.value, revision),
            )
            row = cur.fetchone()
        return row[0] if row else None

    def latest_revision(self, page_slug: str, block: PipelineBlock) -> int | None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT MAX(revision) FROM pipeline_artifacts WHERE page_slug=%s AND block=%s",
                (page_slug, block.value),
            )
            row = cur.fetchone()
        return row[0] if row and row[0] is not None else None

    def load_latest(self, page_slug: str, block: PipelineBlock) -> dict | None:
        rev = self.latest_revision(page_slug, block)
        if rev is None:
            return None
        return self.load(page_slug, block, rev)
