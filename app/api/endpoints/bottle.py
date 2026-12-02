import base64
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse
from sqlalchemy.orm import Session
from typing import List, Optional

from app.db.session import get_db
from app.schemas.bottle import (
    BottleCreate, 
    BottleUpdate, 
    BottleResponse,
    ImageUploadRequest,
    ImageUploadResponse
)
from app.schemas.bottle_import import BottleImportRequest, BottleImportResponse
from app.services.bottle import BottleService, PhotoStorageUnavailable
from app.services.draft_photos import DraftPhotoExpired
from app.services.ollama import ollama_service
from app.services.spirit_type import SpiritTypeService
from app.services.storage import (
    BottleImageNotFound, close_image_response, decode_image_base64, decode_photo_ticket, image_extension,
    open_owned_bottle_image, photo_display_url, read_owned_bottle_image,
)
from app.core.dependencies import get_current_user
from app.core.settings import settings
from app.db.models.user import User

router = APIRouter()
logger = logging.getLogger(__name__)


def bottle_response(record, request: Request) -> BottleResponse:
    response = BottleResponse.model_validate(record)
    response.image_url = photo_display_url(
        record.image_url, record.user_id, settings.BACKEND_URL or str(request.base_url),
    )
    return response


@router.get("/photos/read", response_class=Response)
def read_photo(ticket: str):
    """Redeem an expiring ticket scoped to one bottle photo."""
    try:
        owner, key = decode_photo_ticket(ticket)
    except ValueError as exc:
        raise HTTPException(403, "Invalid or expired photo link.") from exc
    try:
        source = open_owned_bottle_image(key, owner)
    except BottleImageNotFound as exc:
        raise HTTPException(404, "Bottle photo not found.") from exc
    except Exception as exc:
        logger.exception("Could not read a bottle photo")
        raise HTTPException(503, "Bottle photo unavailable.") from exc
    # The ticket contains the validated key. Streaming also serves legacy photos
    # larger than today's upload/analysis limit without buffering them in memory.
    extension = key.rsplit(".", 1)[1]
    return StreamingResponse(
        source.stream(64 * 1024), media_type="image/" + ("jpeg" if extension == "jpg" else extension),
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                 "Content-Security-Policy": "default-src 'none'; sandbox"},
        background=BackgroundTask(close_image_response, source),
    )


@router.post("", response_model=BottleResponse)
def create_bottle(
    bottle: BottleCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        created = BottleService.create_bottle(db=db, bottle_in=bottle, user_id=current_user.id)
        return bottle_response(created, request)
    except DraftPhotoExpired as exc:
        raise HTTPException(409, detail={"code": "photo_expired", "message": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    except PhotoStorageUnavailable as exc:
        raise HTTPException(503, detail=str(exc)) from exc

@router.get("", response_model=List[BottleResponse])
def get_bottles(
    request: Request,
    spirit_type_id: Optional[int] = None,
    # name: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Fetch bottles created by the logged-in user with optional filters for spirit_type_id and name.
    Supports pagination with skip and limit.
    """
    try:
        bottles = BottleService.get_bottles(
            db=db,
            user_id=current_user.id,
            spirit_type_id=spirit_type_id,
            # Filter by the current user's ID
        )
        return [bottle_response(bottle, request) for bottle in bottles]
    except Exception as e:
        print(e)
        raise HTTPException(status_code=500, detail=f"Error retrieving bottles: {str(e)}")

@router.get("/{bottle_id}", response_model=BottleResponse)
def get_bottle(
    bottle_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    db_bottle = BottleService.get_bottle(db=db, bottle_id=bottle_id, user_id=current_user.id)
    if not db_bottle:
        raise HTTPException(status_code=404, detail="Bottle not found")
    return bottle_response(db_bottle, request)

@router.put("/{bottle_id}", response_model=BottleResponse)
def update_bottle(
    bottle_id: int,
    bottle: BottleUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        updated_bottle = BottleService.update_bottle(
            db=db, bottle_id=bottle_id, bottle_in=bottle, user_id=current_user.id
        )
    except DraftPhotoExpired as exc:
        raise HTTPException(409, detail={"code": "photo_expired", "message": str(exc)}) from exc
    except PhotoStorageUnavailable as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not updated_bottle:
        raise HTTPException(status_code=404, detail="Bottle not found")
    return bottle_response(updated_bottle, request)

@router.delete("/{bottle_id}")
def delete_bottle(
    bottle_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    success = BottleService.delete_bottle(
        db=db, bottle_id=bottle_id, user_id=current_user.id
    )
    if not success:
        raise HTTPException(status_code=404, detail="Bottle not found")
    return {"message": "Bottle deleted successfully"}


@router.post("/import", response_model=BottleImportResponse)
async def import_bottle_from_image(
    request: BottleImportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Analyze a stored label photo or a legacy inline image for review."""
    try:
        if request.object_name is not None:
            data = await run_in_threadpool(read_owned_bottle_image, request.object_name, current_user.id)
        else:
            data = decode_image_base64(request.image_base64)
            image_extension(data)
    except BottleImageNotFound:
        raise HTTPException(status_code=404, detail="Bottle photo not found.")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception:
        logger.exception("Could not read the uploaded bottle photo")
        return BottleImportResponse(success=False, error="Could not read the stored photo. Retry analysis.")

    spirit_types = SpiritTypeService.get_spirit_types(db=db, user_id=current_user.id)
    result = await ollama_service.analyze_bottle_image(
        base64.b64encode(data).decode("ascii"), [spirit.name for spirit in spirit_types]
    )
    fields = result.data.model_dump() if result.data else {}
    return BottleImportResponse(
        success=result.success, llm_response=result.llm_response, error=result.error, **fields
    )


@router.post("/upload-image", response_model=ImageUploadResponse)
def upload_bottle_image(
    request: ImageUploadRequest,
    http_request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Upload a bottle image to MinIO object storage.
    
    Returns a short-lived display URL that can also identify the photo when saving.
    The image is stored in MinIO and organized by user ID.
    
    This endpoint is useful for:
    - Uploading an image before creating a bottle
    - Pre-uploading images for the AI import flow
    - Getting a URL to store with the bottle record
    """
    try:
        result = BottleService.upload_bottle_image(
            image_base64=request.image_base64,
            user_id=current_user.id,
            db=db,
        )
        
        return ImageUploadResponse(
            success=result.success,
            url=photo_display_url(result.url, current_user.id, settings.BACKEND_URL or str(http_request.base_url)),
            object_name=result.object_name,
            error=result.error
        )
    except ValueError as exc:
        return ImageUploadResponse(success=False, error=str(exc))
    except PhotoStorageUnavailable as exc:
        raise HTTPException(503, detail=str(exc)) from exc
