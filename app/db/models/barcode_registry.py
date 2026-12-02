from sqlalchemy import Boolean, Column, DateTime, Index, Integer, String, false
from sqlalchemy.sql import func
from app.db.base import Base


class BarcodeRegistry(Base):
    """Shared product templates. Individual inventory bottles have their own IDs."""
    __tablename__ = "barcode_registry"

    id = Column(Integer, primary_key=True, index=True)
    barcode = Column(String, nullable=False, index=True)
    gtin = Column(String(14), nullable=True, index=True)
    needs_review = Column(Boolean, nullable=False, server_default=false())
    # Independently retain historical rows that disagree on one canonical key.
    __table_args__ = (
        Index("ux_barcode_registry_gtin", gtin, unique=True,
              sqlite_where=needs_review.is_(False), postgresql_where=needs_review.is_(False)),
        Index("ux_barcode_registry_legacy_raw", barcode, unique=True,
              sqlite_where=gtin.is_(None), postgresql_where=gtin.is_(None)),
    )

    name = Column(String, nullable=False)
    brand = Column(String, nullable=True)
    flavor_profile = Column(String, nullable=True)
    capacity_ml = Column(Integer, nullable=True)
    spirit_type_name = Column(String, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    created_by_user_id = Column(Integer, nullable=True)
