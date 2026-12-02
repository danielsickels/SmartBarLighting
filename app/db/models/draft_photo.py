from sqlalchemy import Column, Integer, String

from app.db.base import Base


class DraftPhoto(Base):
    __tablename__ = "draft_photos"

    object_name = Column(String, primary_key=True)
    image_url = Column(String, nullable=False)
    expires_at = Column(Integer, nullable=False, index=True)
