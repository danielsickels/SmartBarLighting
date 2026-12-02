from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.db.models.user import User
from app.db.session import get_db
from app.schemas.barcode import (
    BarcodeLookupRequest,
    BarcodeLookupResponse,
    BarcodeRegistryCreate,
    BarcodeRegistryResponse,
)
from app.services.barcode import BarcodeService, CatalogConflict


router = APIRouter()


@router.get("/lookup/{barcode}", response_model=BarcodeLookupResponse)
def lookup_barcode(
    barcode: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Exact lookup for clients that did not retain the symbol format."""
    return BarcodeService.lookup_barcode(db, barcode)


@router.post("/lookup", response_model=BarcodeLookupResponse)
def lookup_scan(
    scan: BarcodeLookupRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return BarcodeService.lookup_barcode(db, scan.rawValue, scan.format)


@router.post("/register", response_model=BarcodeRegistryResponse)
def register_barcode(
    barcode_data: BarcodeRegistryCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Contribute a new template, or return the existing template without changing it."""
    try:
        return BarcodeService.register_barcode(db, barcode_data, current_user.id)
    except CatalogConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
