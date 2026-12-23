"""Support video notes in scheduled broadcasts."""
from alembic import op

revision = "f8b9c0d1e2f3"
down_revision = "f7a8b9c0d1e2"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE scheduled_broadcasts ADD COLUMN video_note_bytes BYTEA")
    op.execute("ALTER TABLE scheduled_broadcasts ADD COLUMN video_note_filename TEXT")


def downgrade():
    op.execute("ALTER TABLE scheduled_broadcasts DROP COLUMN video_note_filename")
    op.execute("ALTER TABLE scheduled_broadcasts DROP COLUMN video_note_bytes")
