"""Remove item-specific GS1 links from shared product templates."""
import re
from collections import defaultdict
from urllib.parse import urlsplit

from alembic import op
import sqlalchemy as sa

revision = "007_catalog_qr_identifiers"
down_revision = "006_draft_photos"
branch_labels = None
depends_on = None


def _product_id(raw):
    # Freeze the accepted Digital Link syntax for databases predating GTINs.
    try:
        url = urlsplit(raw.strip())
        if url.scheme not in {"http", "https"} or not url.hostname:
            return None
    except ValueError:
        return None
    match = re.search(
        r"/01/([0-9]{14})(?:(?:/22/[^/]+)?(?:/10/[^/]+)?(?:/21/[^/]+)?|/235/[^/]+)/?$",
        url.path,
    )
    if match:
        gtin = match[1]
        total = sum(int(ch) * (3 if i % 2 == 0 else 1) for i, ch in enumerate(reversed(gtin[:-1])))
        if int(gtin[-1]) == -total % 10:
            return gtin
    return None


def upgrade():
    db = op.get_bind()
    catalog = sa.table("barcode_registry", sa.column("id"), sa.column("barcode"),
                       sa.column("gtin"), sa.column("needs_review", sa.Boolean()))
    groups = defaultdict(list)
    links = db.execute(sa.select(catalog.c.id, catalog.c.barcode).where(catalog.c.barcode.like("%://%")))
    for row in links:
        gtin = _product_id(row.barcode)
        if gtin:
            groups[gtin].append(row.id)
    for gtin, ids in groups.items():
        group = sa.or_(catalog.c.gtin == gtin, catalog.c.id.in_(ids))
        if db.scalar(sa.select(sa.func.count()).select_from(catalog).where(group)) > 1:
            db.execute(catalog.update().where(group).values(needs_review=True))
        db.execute(catalog.update().where(catalog.c.id.in_(ids)).values(barcode=gtin, gtin=gtin))


def downgrade():
    # No schema change. Discarded serials, lots, and query values stay private.
    pass
