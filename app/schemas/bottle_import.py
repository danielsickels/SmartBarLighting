from pydantic import BaseModel, Field, model_validator
from typing import Optional


class BottleImportRequest(BaseModel):
    """Request schema for bottle import from image"""
    image_base64: str | None = Field(default=None, min_length=1)
    object_name: str | None = Field(default=None, min_length=1, max_length=256)

    @model_validator(mode="after")
    def require_one_image_source(self):
        if (self.image_base64 is None) == (self.object_name is None):
            raise ValueError("Supply exactly one of object_name or image_base64.")
        return self


class BottleImportResponse(BaseModel):
    """Response schema for bottle import analysis"""
    success: bool
    # Extracted bottle data (only present if success=True)
    name: Optional[str] = None
    brand: Optional[str] = None
    flavor_profile: Optional[str] = None
    capacity_ml: Optional[int] = None
    spirit_type: Optional[str] = None
    # LLM response info
    llm_response: Optional[str] = None  # Raw text response from the LLM
    error: Optional[str] = None  # Error message if failed
