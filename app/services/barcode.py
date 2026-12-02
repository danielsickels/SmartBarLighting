from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models.barcode_registry import BarcodeRegistry
from app.schemas.barcode import BarcodeLookupResponse, BarcodeRegistryCreate
from app.services.gtin import classify_barcode


class CatalogConflict(ValueError):
    """Historical records require a human to identify the product."""


class BarcodeService:
    @staticmethod
    def lookup_barcode(db: Session, barcode: str, barcode_format: str | None = None) -> BarcodeLookupResponse:
        code = classify_barcode(barcode, barcode_format)
        entries = db.query(BarcodeRegistry)
        exact = entries.filter(BarcodeRegistry.barcode == barcode)
        # GET callers have no symbology. Preserve old exact lookup whenever
        # there is only one possible record, including a disputed legacy row.
        if barcode_format is None:
            rows = exact.limit(2).all()
            if len(rows) == 1:
                entry = rows[0]
                return BarcodeLookupResponse(found=True, data=entry, kind="product",
                                             gtin=entry.gtin, message="Barcode found in registry")
            if len(rows) > 1:
                return BarcodeLookupResponse(found=False, kind="conflict", message="Scan again to identify the barcode format.")
            if "://" in barcode:
                code = classify_barcode(barcode, "QR_CODE")

        if code.gtin:
            rows = entries.filter(BarcodeRegistry.gtin == code.gtin).limit(2).all()
            if any(row.needs_review for row in rows):
                return BarcodeLookupResponse(found=False, kind="conflict", gtin=code.gtin,
                                             message="Existing product records for this code need review.")
            if rows:
                return BarcodeLookupResponse(found=True, data=rows[0], kind="product", gtin=code.gtin,
                                             message="Barcode found in registry")
            if exact.filter(BarcodeRegistry.gtin.is_(None)).first():
                return BarcodeLookupResponse(found=False, kind="conflict", gtin=code.gtin,
                                             message="An older record has this code without a verified format.")
            return BarcodeLookupResponse(found=False, kind="product", gtin=code.gtin,
                                         message="Product is not in the shared catalog.")

        if code.kind == "unrecognized":
            return BarcodeLookupResponse(found=False, kind=code.kind,
                                         message="The product code failed format or check-digit validation.")
        # Existing non-retail linear codes can still prefill inventory. QR text
        # and URLs are displayed as content unless a product identity was decoded.
        if (barcode_format or "").upper().replace("-", "").replace("_", "").replace(" ", "") in {"CODE39", "CODE128", "UNKNOWN", ""}:
            matches = exact.limit(2).all()
            if len(matches) == 1:
                return BarcodeLookupResponse(found=True, kind="product", data=matches[0],
                                             message="Exact match for a legacy catalog entry.")
        return BarcodeLookupResponse(found=False, kind="content", message="Decoded content has no retail product identifier.")

    @staticmethod
    def register_barcode(db: Session, barcode_data: BarcodeRegistryCreate, user_id: int | None = None) -> BarcodeRegistry:
        lookup = BarcodeService.lookup_barcode(db, barcode_data.barcode, barcode_data.format)
        if lookup.found:
            return db.get(BarcodeRegistry, lookup.data.id)
        if lookup.kind == "conflict":
            raise CatalogConflict(lookup.message)
        if not lookup.gtin:
            raise ValueError("A validated retail GTIN is required to contribute a new product.")

        fields = barcode_data.model_dump(exclude={"format"})
        # A GS1 link can identify an individual item by lot or serial. Share
        # only the product ID. Linear codes retain their original symbology.
        if "://" in fields["barcode"]:
            fields["barcode"] = lookup.gtin
        entry = BarcodeRegistry(**fields, gtin=lookup.gtin, created_by_user_id=user_id)
        db.add(entry)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            # A simultaneous contributor may already have committed this GTIN.
            existing = db.query(BarcodeRegistry).filter_by(gtin=lookup.gtin, needs_review=False).first()
            if existing is None:
                raise
            return existing
        db.refresh(entry)
        return entry
