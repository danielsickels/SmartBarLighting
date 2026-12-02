"""Track photo uploads until a bottle adopts them."""
from alembic import op
import sqlalchemy as sa


revision = "006_draft_photos"
down_revision = "005_catalog_gtin"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "draft_photos",
        sa.Column("object_name", sa.String(), primary_key=True),
        sa.Column("image_url", sa.String(), nullable=False),
        sa.Column("expires_at", sa.Integer(), nullable=False),
    )
    op.create_index("ix_draft_photos_expires_at", "draft_photos", ["expires_at"])


def downgrade():
    op.drop_table("draft_photos")
