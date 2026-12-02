"""Give each validated retail product one canonical GTIN.

Revision ID: 005_catalog_gtin
Revises: 004_barcode_registry
"""
import logging
from collections import defaultdict

from alembic import op
import sqlalchemy as sa


revision = "005_catalog_gtin"
down_revision = "004_barcode_registry"
branch_labels = None
depends_on = None
logger = logging.getLogger("alembic.runtime.migration")


def _legacy_gtin(value):
    # Frozen migration rule: eight-digit historical scans lack the symbology
    # needed to distinguish UPC-E from EAN-8. Keep those as exact-match rows.
    if len(value) not in (12, 13, 14) or not value.isascii() or not value.isdigit():
        return None
    total = sum(int(digit) * (3 if i % 2 == 0 else 1)
                for i, digit in enumerate(reversed(value[:-1])))
    return value.zfill(14) if int(value[-1]) == (-total) % 10 else None


def upgrade():
    op.add_column("barcode_registry", sa.Column("gtin", sa.String(14), nullable=True))
    op.add_column("barcode_registry", sa.Column("needs_review", sa.Boolean(), nullable=False,
                                               server_default=sa.false()))
    registry = sa.table("barcode_registry", sa.column("id"), sa.column("barcode"),
                        sa.column("gtin"), sa.column("needs_review", sa.Boolean()))
    db = op.get_bind()
    groups = defaultdict(list)
    for row in db.execute(sa.select(registry.c.id, registry.c.barcode)):
        gtin = _legacy_gtin(row.barcode)
        if gtin:
            groups[gtin].append(row.id)
    for gtin, ids in groups.items():
        db.execute(registry.update().where(registry.c.id.in_(ids)).values(gtin=gtin, needs_review=len(ids) > 1))
    collision_count = sum(len(ids) > 1 for ids in groups.values())
    if collision_count:
        logger.warning("%d catalog GTIN groups require review; all original templates were preserved.", collision_count)

    op.drop_index("ix_barcode_registry_barcode", table_name="barcode_registry")
    op.create_index("ix_barcode_registry_barcode", "barcode_registry", ["barcode"])
    op.create_index("ix_barcode_registry_gtin", "barcode_registry", ["gtin"])
    op.create_index("ux_barcode_registry_gtin", "barcode_registry", ["gtin"], unique=True,
                    sqlite_where=sa.text("needs_review IS FALSE"), postgresql_where=sa.text("needs_review IS FALSE"))
    op.create_index("ux_barcode_registry_legacy_raw", "barcode_registry", ["barcode"], unique=True,
                    sqlite_where=sa.text("gtin IS NULL"), postgresql_where=sa.text("gtin IS NULL"))


def downgrade():
    registry = sa.table("barcode_registry", sa.column("barcode"))
    duplicate = (sa.select(registry.c.barcode).group_by(registry.c.barcode)
                 .having(sa.func.count() > 1).limit(1))
    if op.get_bind().execute(duplicate).first():
        raise RuntimeError("Resolve records sharing the same raw barcode before downgrading the catalog.")
    op.drop_index("ix_barcode_registry_gtin", table_name="barcode_registry")
    op.drop_index("ux_barcode_registry_gtin", table_name="barcode_registry")
    op.drop_index("ux_barcode_registry_legacy_raw", table_name="barcode_registry")
    op.drop_index("ix_barcode_registry_barcode", table_name="barcode_registry")
    op.create_index("ix_barcode_registry_barcode", "barcode_registry", ["barcode"], unique=True)
    with op.batch_alter_table("barcode_registry") as batch:
        batch.drop_column("needs_review")
        batch.drop_column("gtin")
