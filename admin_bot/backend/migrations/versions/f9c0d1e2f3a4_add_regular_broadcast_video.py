"""Distinguish ordinary videos from existing video notes."""
from alembic import op
revision = 'f9c0d1e2f3a4'
down_revision = 'f8b9c0d1e2f3'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('ALTER TABLE scheduled_broadcasts ADD COLUMN video_is_round BOOLEAN NOT NULL DEFAULT true')


def downgrade():
    op.execute('ALTER TABLE scheduled_broadcasts DROP COLUMN video_is_round')
