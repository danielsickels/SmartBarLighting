from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class BarcodeLookupRequest(BaseModel):
    rawValue: str = Field(min_length=1, max_length=4096)
    format: str = Field(min_length=1, max_length=64)


class BarcodeRegistryBase(BaseModel):
    barcode: str = Field(min_length=1, max_length=4096)
    name: str
    brand: str | None = None
    flavor_profile: str | None = None
    capacity_ml: int | None = None
    spirit_type_name: str | None = None


class BarcodeRegistryCreate(BarcodeRegistryBase):
    format: str | None = Field(default=None, max_length=64)


class BarcodeRegistryResponse(BarcodeRegistryBase):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: datetime | None = None
    gtin: str | None = None


class BarcodeLookupResponse(BaseModel):
    found: bool
    data: BarcodeRegistryResponse | None = None
    message: str | None = None
    kind: Literal["product", "content", "unrecognized", "conflict"]
    gtin: str | None = None
