-- Postgres DDL для оркестратора пайплайна A->B->C->D->E (ТЗ раздел 3, Этап 2).
--
-- НЕ прогнан против живого сервера — в этой рабочей среде нет доступного Postgres
-- (проверено: нет psql/docker/процесса на 5432). Накатить перед первым использованием:
--   psql "$DATABASE_URL" -f orchestrator/schema.sql
--
-- Три таблицы:
--   pipeline_artifacts  — версионированное хранилище block_a.json..block_e.json (JSONB).
--   pipeline_transitions — журнал гейтов/retry-решений (orchestrator/journal.py).
--   pipeline_runs        — текущее состояние страницы одной строкой (для быстрого списка).

CREATE TABLE IF NOT EXISTS pipeline_artifacts (
    id             BIGSERIAL PRIMARY KEY,
    page_slug      TEXT NOT NULL,
    block          TEXT NOT NULL CHECK (block IN ('A', 'B', 'C', 'D', 'E')),
    revision       INT NOT NULL CHECK (revision >= 1),
    data           JSONB NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (page_slug, block, revision)
);

CREATE INDEX IF NOT EXISTS idx_pipeline_artifacts_page_block
    ON pipeline_artifacts (page_slug, block, revision DESC);

CREATE TABLE IF NOT EXISTS pipeline_transitions (
    id                 BIGSERIAL PRIMARY KEY,
    page_slug          TEXT NOT NULL,
    from_block         TEXT NOT NULL CHECK (from_block IN ('A', 'B', 'C', 'D', 'E')),
    to_block           TEXT CHECK (to_block IN ('A', 'B', 'C', 'D', 'E')),
    gate_name          TEXT NOT NULL,
    gate_status        TEXT NOT NULL CHECK (gate_status IN ('passed', 'failed', 'blocked_human_review')),
    retry_decision     TEXT NOT NULL CHECK (retry_decision IN ('advance', 'retry', 'escalate', 'human_review')),
    attempt_number     INT NOT NULL DEFAULT 0,
    reason             TEXT NOT NULL,
    warnings           JSONB NOT NULL DEFAULT '[]'::jsonb,
    artifact_revision  INT NOT NULL,
    occurred_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_pipeline_transitions_page
    ON pipeline_transitions (page_slug, occurred_at ASC);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    page_slug       TEXT PRIMARY KEY,
    current_block   TEXT NOT NULL CHECK (current_block IN ('A', 'B', 'C', 'D', 'E')),
    status          TEXT NOT NULL CHECK (
                        status IN ('running', 'ready', 'ready_blocked', 'escalated', 'published')
                    ),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Этап 8 (ТЗ раздел 8, п.8: "Интеграции публикации. CMS API, journal/versioning
-- (90-дневная ревизия, significant update)") — таблицы ниже НЕ прогнаны против
-- живого сервера, тот же статус, что у трёх таблиц выше (см. докстринг файла).

CREATE TABLE IF NOT EXISTS page_publications (
    id                      BIGSERIAL PRIMARY KEY,
    page_slug               TEXT NOT NULL,
    revision                INT NOT NULL CHECK (revision >= 1),
    cms_page_id             TEXT,
    url                     TEXT,
    is_significant_update   BOOLEAN NOT NULL DEFAULT false,
    change_summary          TEXT NOT NULL DEFAULT '',
    published_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (page_slug, revision)
);

CREATE INDEX IF NOT EXISTS idx_page_publications_page
    ON page_publications (page_slug, published_at DESC);

CREATE TABLE IF NOT EXISTS human_review_queue (
    id                  BIGSERIAL PRIMARY KEY,
    page_slug           TEXT NOT NULL,
    revision            INT NOT NULL CHECK (revision >= 1),
    fact                TEXT NOT NULL,
    action_required     TEXT NOT NULL,
    status              TEXT NOT NULL CHECK (status IN ('pending_verification', 'verified', 'rejected')),
    reviewer            TEXT,
    resolved_at         TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_human_review_queue_status
    ON human_review_queue (status, created_at ASC);

CREATE TABLE IF NOT EXISTS monitoring_snapshots (
    id                      BIGSERIAL PRIMARY KEY,
    page_slug               TEXT NOT NULL,
    snapshot_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
    phase                   TEXT NOT NULL CHECK (phase IN ('top_k_entry', 'rerank_optimization', 'mature')),
    days_since_publication  INT NOT NULL,
    total_impressions       BIGINT NOT NULL,
    avg_position            DOUBLE PRECISION,
    strength_score          INT NOT NULL CHECK (strength_score BETWEEN 0 AND 100),
    healthy                 BOOLEAN NOT NULL,
    revision_due            BOOLEAN NOT NULL DEFAULT false,
    recommended_actions     TEXT[] NOT NULL DEFAULT '{}',
    reasons                 TEXT[] NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_monitoring_snapshots_page
    ON monitoring_snapshots (page_slug, snapshot_at DESC);
