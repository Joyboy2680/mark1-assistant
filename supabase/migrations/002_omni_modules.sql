-- ============================================================================
-- Personal Assistant Mark 1 — Omni-Assistant Expansion Schema
-- Adds lightweight `expenses` and `memories` (Second Brain) tables
-- ============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS expenses (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    inbox_log_id    BIGINT REFERENCES inbox_logs(id) ON DELETE SET NULL,
    item            TEXT NOT NULL CHECK (char_length(trim(item)) > 0),
    amount          NUMERIC(12, 2) NOT NULL CHECK (amount > 0),
    currency        TEXT NOT NULL DEFAULT 'THB',
    category        TEXT NOT NULL DEFAULT 'general'
                    CHECK (category IN ('food', 'transport', 'bills', 'shopping', 'general')),
    spent_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_expenses_spent_at ON expenses (spent_at DESC);

CREATE TABLE IF NOT EXISTS memories (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    inbox_log_id    BIGINT REFERENCES inbox_logs(id) ON DELETE SET NULL,
    topic           TEXT NOT NULL CHECK (char_length(trim(topic)) > 0),
    content         TEXT NOT NULL CHECK (char_length(trim(content)) > 0),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_memories_created_at ON memories (created_at DESC);

COMMIT;
