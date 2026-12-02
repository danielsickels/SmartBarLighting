"""Add image_url and barcode columns to bottles table

Revision ID: 002_bottle_image_barcode
Revises: 001_convert_ingredients
Create Date: 2026-01-04

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '002_bottle_image_barcode'
down_revision = '001_convert_ingredients'
branch_labels = None
depends_on = None


def upgrade():
    # Add image_url column (Text for base64 data)
    op.add_column('bottles', sa.Column('image_url', sa.Text(), nullable=True))

    # Add barcode column with index
    op.add_column('bottles', sa.Column('barcode', sa.String(), nullable=True))
    op.create_index(op.f('ix_bottles_barcode'), 'bottles', ['barcode'], unique=False)


def downgrade():
    op.drop_index(op.f('ix_bottles_barcode'), table_name='bottles')
    op.drop_column('bottles', 'barcode')
    op.drop_column('bottles', 'image_url')
