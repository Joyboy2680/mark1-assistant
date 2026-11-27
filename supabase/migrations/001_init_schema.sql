-- ============================================================================
-- Personal Assistant Mark 1 — Step 1 Schema Migration
-- Target: Supabase PostgreSQL 15+ (All timestamps stored in UTC)
-- ============================================================================

BEGIN;

-- 1. Raw Input & Audit Trail (Enforces Telegram Webhook Idempotency)
CREATE TABLE IF NOT EXISTS inbox_logs (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    telegram_update_id  BIGINT UNIQUE,
    source              TEXT NOT NULL DEFAULT 'telegram'
                        CHECK (source IN ('telegram', 'web', 'cron')),
    raw_text            TEXT NOT NULL,
    parsed_intent       TEXT,
    parsed_payload      JSONB,
    validation_status   TEXT NOT NULL
                        CHECK (validation_status IN ('fast_path', 'valid', 'validation_failed', 'llm_error')),
    error_message       TEXT,
    latency_ms          INTEGER CHECK (latency_ms IS NULL OR latency_ms >= 0),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Tasks & Reminders (Sequential BIGINT IDs for low-friction `#12` chat refs)
CREATE TABLE IF NOT EXISTS tasks (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    inbox_log_id        BIGINT REFERENCES inbox_logs(id) ON DELETE SET NULL,
    title               TEXT NOT NULL CHECK (char_length(trim(title)) > 0),
    notes               TEXT,
    status              TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'done', 'canceled')),
    priority            TEXT NOT NULL DEFAULT 'normal'
                        CHECK (priority IN ('low', 'normal', 'high')),
    due_at              TIMESTAMPTZ,
    remind_at           TIMESTAMPTZ,
    reminder_sent_at    TIMESTAMPTZ,
    recurrence_rule     TEXT
                        CHECK (recurrence_rule IS NULL OR recurrence_rule IN ('daily', 'weekdays', 'weekly', 'monthly')),
    completed_at        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Automatic updated_at maintenance trigger
CREATE OR REPLACE FUNCTION set_tasks_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_tasks_updated_at ON tasks;
CREATE TRIGGER trg_tasks_updated_at
    BEFORE UPDATE ON tasks
    FOR EACH ROW
    EXECUTE FUNCTION set_tasks_updated_at();

-- Partial index for Step 3 1-minute reminder polling
CREATE INDEX IF NOT EXISTS idx_tasks_due_reminders
    ON tasks (remind_at)
    WHERE status = 'pending' AND remind_at IS NOT NULL AND reminder_sent_at IS NULL;

-- Partial index for /today, /list, and daily briefings
CREATE INDEX IF NOT EXISTS idx_tasks_pending_schedule
    ON tasks (due_at NULLS LAST, priority)
    WHERE status = 'pending';

COMMIT;
