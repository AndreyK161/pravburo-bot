"""Durable Telegram start events and retryable delivery to link analytics."""
from alembic import op

revision = "f7a8b9c0d1e2"
down_revision = "e5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE telegram_start_tracking (
            singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
            started_at TIMESTAMPTZ
        );
        INSERT INTO telegram_start_tracking(singleton) VALUES(TRUE);
        CREATE TABLE telegram_start_identities (
            bot_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            analytics_id UUID NOT NULL UNIQUE,
            PRIMARY KEY(bot_id, user_id)
        );
        CREATE TABLE telegram_start_events (
            id UUID PRIMARY KEY,
            bot_id BIGINT NOT NULL,
            chat_id BIGINT NOT NULL,
            message_id BIGINT NOT NULL,
            analytics_id UUID NOT NULL,
            occurred_at TIMESTAMPTZ NOT NULL,
            recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            raw_payload TEXT NOT NULL,
            attribution JSONB NOT NULL DEFAULT '{}'::jsonb,
            is_new_user BOOLEAN NOT NULL,
            delivered_at TIMESTAMPTZ,
            attempts INTEGER NOT NULL DEFAULT 0,
            next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE(bot_id, chat_id, message_id)
        );
        CREATE INDEX ix_start_events_pending ON telegram_start_events(next_attempt_at, recorded_at)
            WHERE delivered_at IS NULL;
        CREATE INDEX ix_start_events_time ON telegram_start_events(occurred_at);
    """)


def downgrade():
    op.execute("DROP TABLE telegram_start_events; DROP TABLE telegram_start_identities; DROP TABLE telegram_start_tracking")
