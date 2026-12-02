"""Track the shared barcode registry in Alembic."""
from alembic import op
import sqlalchemy as sa

from migrations.ingredients import convert_ingredients

revision = "004_barcode_registry"
down_revision = "003_minio_image_reference"


def upgrade():
    # Some installs stamped revision 001 when its upgrade was a no-op.
    convert_ingredients()
    if op.get_context().config.attributes.get("verified_legacy_registry"):
        return
    op.create_table(
        "barcode_registry",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("barcode", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("brand", sa.String()),
        sa.Column("flavor_profile", sa.String()),
        sa.Column("capacity_ml", sa.Integer()),
        sa.Column("spirit_type_name", sa.String()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("created_by_user_id", sa.Integer()),
    )
    op.create_index("ix_barcode_registry_id", "barcode_registry", ["id"])
    op.create_index("ix_barcode_registry_barcode", "barcode_registry", ["barcode"], unique=True)


def downgrade():
    op.drop_table("barcode_registry")
