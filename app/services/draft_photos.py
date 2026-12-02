"""Recover unfinished uploads even if a browser or API worker disappears."""
import logging
import time

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.db.models.bottle import Bottle
from app.db.models.draft_photo import DraftPhoto
from app.db.session import SessionLocal
from app.services.storage import get_storage_service


logger = logging.getLogger(__name__)
DRAFT_LIFETIME_SECONDS = 24 * 60 * 60


class DraftPhotoExpired(ValueError):
    """An upload expired before a bottle adopted it."""


def adopt_photo(db: Session, object_name: str, image_url: str, user_id: int) -> None:
    # This write is committed with the bottle. An expired or reclaimed draft
    # cannot be revived by a client that still has its original upload response.
    adopted = db.execute(delete(DraftPhoto).where(
        DraftPhoto.object_name == object_name,
        DraftPhoto.expires_at > int(time.time()),
    ))
    if adopted.rowcount:
        return
    existing = db.scalar(select(Bottle.id).where(
        Bottle.user_id == user_id, Bottle.image_url == image_url,
    ).limit(1))
    if existing is None:
        raise DraftPhotoExpired("This photo is no longer available. Upload it again before saving.")


def cleanup_expired_photos(sessions=SessionLocal) -> None:
    cutoff = int(time.time())
    with sessions() as db:
        expired = db.scalars(select(DraftPhoto.object_name).where(DraftPhoto.expires_at <= cutoff)).all()
    for key in expired:
        try:
            with sessions.begin() as db:
                # Serialize with adoption *before* touching remote storage. If
                # a bottle transaction won the race its pending row is gone.
                url = db.scalar(update(DraftPhoto).where(
                    DraftPhoto.object_name == key, DraftPhoto.expires_at <= cutoff,
                ).values(expires_at=0).returning(DraftPhoto.image_url))
                if url is None:
                    continue
                if db.scalar(select(Bottle.id).where(Bottle.image_url == url).limit(1)) is not None:
                    db.execute(delete(DraftPhoto).where(DraftPhoto.object_name == key))
                    continue
            # Keep the expired row through a timeout/crash, so the next sweep
            # retries. No DB write lock is held while waiting for MinIO.
            if get_storage_service().delete_image(key):
                with sessions.begin() as db:
                    db.execute(delete(DraftPhoto).where(DraftPhoto.object_name == key))
        except Exception:
            logger.exception("Could not clean up expired bottle photo %s", key)
