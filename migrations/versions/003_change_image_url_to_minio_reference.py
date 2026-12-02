"""Change image_url from base64 Text to MinIO URL String reference

This migration converts the image_url column from storing base64 data
to storing MinIO object storage URLs/references.

Revision ID: 003_minio_image_reference
Revises: 002_bottle_image_barcode
Create Date: 2026-01-05

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '003_minio_image_reference'
down_revision = '002_bottle_image_barcode'
branch_labels = None
depends_on = None


def upgrade():
    """
    Convert image_url from Text (base64 data) to String (MinIO URL reference).

    Note: This migration changes the column type. Any existing base64 data
    will need to be migrated separately (uploaded to MinIO and references updated).
    The column type change from Text to String should preserve existing data,
    but base64 data will no longer be valid - it should be replaced with MinIO URLs.
    """
    # SQLite doesn't support ALTER COLUMN, so we need to use batch operations
    with op.batch_alter_table('bottles') as batch_op:
        # Change column type from Text to String (VARCHAR)
        # This stores the MinIO object URL or object name
        batch_op.alter_column(
            'image_url',
            existing_type=sa.Text(),
            type_=sa.String(512),  # URL should fit in 512 chars
            existing_nullable=True,
            comment='MinIO object storage URL for bottle image'
        )


def downgrade():
    """
    Revert image_url back to Text type for base64 storage.
    """
    with op.batch_alter_table('bottles') as batch_op:
        batch_op.alter_column(
            'image_url',
            existing_type=sa.String(512),
            type_=sa.Text(),
            existing_nullable=True,
            comment='Base64 encoded image data'
        )
