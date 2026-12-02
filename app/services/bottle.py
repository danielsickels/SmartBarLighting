import logging
import time
from typing import Optional
from sqlalchemy.orm import Session
from app.db.models.bottle import Bottle
from app.db.models.draft_photo import DraftPhoto
from app.db.models.spirit_type import SpiritType
from app.schemas.bottle import BottleCreate, BottleUpdate
from app.services.draft_photos import DRAFT_LIFETIME_SECONDS, adopt_photo
from app.services.storage import (
    UploadResult, decode_image_base64, get_storage_service, image_extension,
    owned_object_from_url, resolve_photo_reference,
)

logger = logging.getLogger(__name__)


def _is_base64_data(data: str) -> bool:
    # Raw encodings of the JPEG, PNG, GIF and WebP signatures supported by storage.
    return data.startswith(('data:', '/9j/', 'iVBORw0K', 'R0lGOD', 'UklGR'))


class PhotoStorageUnavailable(Exception):
    """Photo storage failed before inventory changes were committed."""


class BottleService:
    @staticmethod
    def _process_image(db: Session, image_data: str, user_id: int) -> str:
        image_url = resolve_photo_reference(image_data, user_id)
        if _is_base64_data(image_url):
            result = BottleService.upload_bottle_image(image_url, user_id, db)
            if not result.success or not result.url:
                raise PhotoStorageUnavailable("The photo could not be stored. Retry the upload.")
            image_url = result.url
        key = owned_object_from_url(image_url, user_id)
        if key:
            adopt_photo(db, key, image_url, user_id)
        return image_url

    @staticmethod
    def _cleanup_old_image(db: Session, old_url: Optional[str], user_id: int) -> None:
        """After commit, remove an owned upload only if no bottle still references it."""
        object_name = owned_object_from_url(old_url, user_id)
        if not object_name:
            return

        try:
            reference = db.query(Bottle.id).filter(Bottle.image_url == old_url).first()
            if reference is None:
                get_storage_service().delete_image(object_name)
        except Exception as e:
            logger.error(f"Error cleaning up old image: {e}")
    
    @staticmethod
    def create_bottle(db: Session, bottle_in: BottleCreate, user_id: int) -> Bottle:
        spirit_type = db.query(SpiritType).filter(SpiritType.id == bottle_in.spirit_type_id, SpiritType.user_id == user_id).first()
        if not spirit_type:
            raise ValueError(f"Spirit type with ID {bottle_in.spirit_type_id} does not exist.")
        
        # Convert to dict and process image
        bottle_data = bottle_in.model_dump()
        
        # Process image - upload to MinIO if base64
        if bottle_data.get('image_url'):
            bottle_data['image_url'] = BottleService._process_image(
                db, bottle_data['image_url'],
                user_id
            )
        
        bottle = Bottle(**bottle_data, user_id=user_id)
        db.add(bottle)
        db.commit()
        db.refresh(bottle)
        return bottle

    @staticmethod
    def get_bottles(db: Session, user_id: int, spirit_type_id: Optional[int] = None):
        query = db.query(Bottle).filter(Bottle.user_id == user_id)
        if spirit_type_id is not None:
            query = query.filter(Bottle.spirit_type_id == spirit_type_id)
        return query.all()

    @staticmethod
    def get_bottle(db: Session, bottle_id: int, user_id: int = None):
        query = db.query(Bottle).filter(Bottle.id == bottle_id)
        if user_id is not None:
            query = query.filter(Bottle.user_id == user_id)
        return query.first()

    @staticmethod
    def update_bottle(db: Session, bottle_id: int, bottle_in: BottleUpdate, user_id: int):
        bottle = db.query(Bottle).filter(Bottle.id == bottle_id, Bottle.user_id == user_id).first()
        if not bottle:
            return None
        
        # Validate spirit_type_id if being updated
        if bottle_in.spirit_type_id is not None:
            spirit_type = db.query(SpiritType).filter(
                SpiritType.id == bottle_in.spirit_type_id, 
                SpiritType.user_id == user_id
            ).first()
            if not spirit_type:
                raise ValueError(f"Spirit type with ID {bottle_in.spirit_type_id} does not exist.")
        
        # Get update data
        update_data = bottle_in.model_dump(exclude_unset=True)
        
        old_image_url = bottle.image_url
        if update_data.get('image_url') and update_data['image_url'] != old_image_url:
            new_image_url = BottleService._process_image(
                db, update_data['image_url'],
                user_id
            )
            if not new_image_url:
                raise ValueError("Could not store the replacement photo. The original photo was kept.")
            update_data['image_url'] = new_image_url
        
        # Update only provided fields
        for field, value in update_data.items():
            setattr(bottle, field, value)

        db.commit()
        db.refresh(bottle)
        if old_image_url != bottle.image_url:
            BottleService._cleanup_old_image(db, old_image_url, user_id)
        return bottle

    @staticmethod
    def delete_bottle(db: Session, bottle_id: int, user_id: int):
        bottle = db.query(Bottle).filter(Bottle.id == bottle_id, Bottle.user_id == user_id).first()
        if bottle:
            old_image_url = bottle.image_url
            db.delete(bottle)
            db.commit()
            BottleService._cleanup_old_image(db, old_image_url, user_id)
            return True
        return False
    
    @staticmethod
    def upload_bottle_image(image_base64: str, user_id: int, db: Session) -> UploadResult:
        data = decode_image_base64(image_base64)
        extension = image_extension(data)
        try:
            storage = get_storage_service()
        except Exception as exc:
            raise PhotoStorageUnavailable("Photo storage is unavailable. Retry the upload.") from exc
        key = storage.generate_object_name(user_id, extension)
        # Reserve before writing to MinIO. If the process stops after a PUT
        # or a bottle transaction rolls back, the sweeper still knows the key.
        db.add(DraftPhoto(
            object_name=key,
            image_url=storage.get_public_url(key),
            expires_at=int(time.time()) + DRAFT_LIFETIME_SECONDS,
        ))
        db.commit()
        return storage.upload_image_from_bytes(data, user_id, object_name=key)
