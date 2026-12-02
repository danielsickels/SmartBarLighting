"""
MinIO Object Storage Service for handling bottle image uploads.

This service manages file uploads to MinIO, generates unique object names,
and provides URLs for accessing stored images.
"""
import logging
import uuid
import base64
import binascii
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from io import BytesIO
from typing import Optional
from urllib.parse import parse_qs, urlsplit

from jose import JWTError, jwt
from minio import Minio
from minio.error import S3Error

from app.core.settings import settings

logger = logging.getLogger(__name__)
MAX_IMAGE_BYTES = 10 * 1024 * 1024


class BottleImageNotFound(Exception):
    """A requested image is missing or does not belong to the current user."""


def decode_image_base64(value: str) -> bytes:
    if value.startswith("data:"):
        _, separator, value = value.partition(",")
        if not separator:
            raise ValueError("Invalid image data URL.")
    if len(value) > 4 * ((MAX_IMAGE_BYTES + 2) // 3):
        raise ValueError("Bottle photos must be at most 10 MiB.")
    try:
        data = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("The photo does not contain valid base64 image data.") from exc
    return data


def image_extension(data: bytes) -> str:
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Bottle photos must be at most 10 MiB.")
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return "png"
    if data.startswith(b'\xff\xd8\xff'):
        return "jpg"
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return "gif"
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return "webp"
    raise ValueError("Use a JPEG, PNG, GIF or WebP photo.")


IMAGE_KEY = re.compile(r"bottles/([0-9]+)/[0-9a-f]{32}\.(?:jpg|jpeg|png|gif|webp)")


def _owns_image_key(object_name: str, user_id: int) -> bool:
    match = IMAGE_KEY.fullmatch(object_name)
    return match is not None and match[1] == str(user_id)


def _bucket_url(bucket_name: str) -> str:
    scheme = "https" if settings.MINIO_SECURE else "http"
    origin = settings.MINIO_PUBLIC_URL or f"{scheme}://{settings.MINIO_ENDPOINT}"
    return f"{origin.rstrip('/')}/{bucket_name}/"


def managed_object_from_url(url: str | None) -> str | None:
    prefix = _bucket_url(settings.MINIO_BUCKET_NAME)
    if url and url.startswith(prefix):
        key = url[len(prefix):]
        if IMAGE_KEY.fullmatch(key):
            return key
    return None


def owned_object_from_url(url: str | None, user_id: int) -> str | None:
    key = managed_object_from_url(url)
    return key if key and _owns_image_key(key, user_id) else None


PHOTO_READ_PATH = "/bottles/photos/read"
PHOTO_AUDIENCE = "bottle-photo"


def photo_display_url(reference: str | None, user_id: int, api_base: str) -> str | None:
    key = managed_object_from_url(reference)
    if key is None:
        return reference  # Existing external URLs and inline photos.
    if not _owns_image_key(key, user_id):
        return None
    claims = {
        "aud": PHOTO_AUDIENCE,
        "sub": str(user_id),
        "key": key,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
    }
    token = jwt.encode(claims, settings.SECRET_KEY, algorithm=settings.H_ALGORITHM)
    return f"{api_base.rstrip('/')}{PHOTO_READ_PATH}?ticket={token}"


def decode_photo_ticket(ticket: str, *, verify_expiry: bool = True) -> tuple[int, str]:
    try:
        claims = jwt.decode(
            ticket, settings.SECRET_KEY, algorithms=[settings.H_ALGORITHM],
            audience=PHOTO_AUDIENCE,
            options={"require_aud": True, "require_exp": verify_expiry, "verify_exp": verify_expiry},
        )
        owner = int(claims["sub"])
        key = claims["key"]
        if not _owns_image_key(key, owner):
            raise ValueError()
        return owner, key
    except (JWTError, KeyError, ValueError, TypeError) as exc:
        raise ValueError("Invalid or expired photo link.") from exc


def resolve_photo_reference(url: str, user_id: int) -> str:
    parts = urlsplit(url)
    if parts.path.endswith(PHOTO_READ_PATH):
        ticket = parse_qs(parts.query).get("ticket")
        if ticket:
            # Saving requires an authenticated owner and an adoptable object.
            # An expired display ticket can still identify that owner's draft.
            owner, key = decode_photo_ticket(ticket[0], verify_expiry=False)
            if owner != user_id:
                raise ValueError("This photo belongs to another account.")
            return _bucket_url(settings.MINIO_BUCKET_NAME) + key
    key = managed_object_from_url(url)
    if key and not _owns_image_key(key, user_id):
        raise ValueError("This photo belongs to another account.")
    return url


def open_owned_bottle_image(object_name: str, user_id: int):
    if not _owns_image_key(object_name, user_id):
        raise BottleImageNotFound()
    storage = get_storage_service()
    try:
        return storage.client.get_object(storage.bucket_name, object_name)
    except S3Error as exc:
        if exc.code in {"NoSuchKey", "NoSuchObject", "NotFound"}:
            raise BottleImageNotFound() from exc
        raise


def close_image_response(response) -> None:
    response.close()
    response.release_conn()


def read_owned_bottle_image(object_name: str, user_id: int) -> bytes:
    response = open_owned_bottle_image(object_name, user_id)
    try:
        data = response.read(MAX_IMAGE_BYTES + 1)
        image_extension(data)
        return data
    finally:
        close_image_response(response)


@dataclass
class UploadResult:
    """Result of an image upload operation"""
    success: bool
    object_name: Optional[str] = None
    url: Optional[str] = None
    error: Optional[str] = None


class StorageService:
    """Service for handling MinIO object storage operations"""
    
    def __init__(self):
        """Connect using the application account for the provisioned private bucket."""
        if not (settings.MINIO_ENDPOINT and settings.MINIO_ACCESS_KEY and settings.MINIO_SECRET_KEY):
            raise RuntimeError("Configure the MinIO endpoint and application credentials for photo storage.")
        self.client = Minio(
            endpoint=settings.MINIO_ENDPOINT,
            access_key=settings.MINIO_ACCESS_KEY,
            secret_key=settings.MINIO_SECRET_KEY,
            secure=settings.MINIO_SECURE
        )
        self.bucket_name = settings.MINIO_BUCKET_NAME
        logger.info(f"Initialized MinIO storage service with bucket: {self.bucket_name}")
    
    def generate_object_name(self, user_id: int, file_extension: str = "jpg") -> str:
        """
        Generate a unique object name for the uploaded file.
        
        Format: bottles/{user_id}/{uuid}.{extension}
        """
        unique_id = uuid.uuid4().hex
        return f"bottles/{user_id}/{unique_id}.{file_extension}"
    
    def _get_content_type(self, extension: str) -> str:
        """Get MIME type for file extension"""
        content_types = {
            'jpg': 'image/jpeg',
            'jpeg': 'image/jpeg',
            'png': 'image/png',
            'gif': 'image/gif',
            'webp': 'image/webp'
        }
        return content_types.get(extension.lower(), 'image/jpeg')
    
    def get_public_url(self, object_name: str) -> str:
        """
        Build the stable database reference for an object in the private bucket.
        
        Uses MINIO_PUBLIC_URL if configured, otherwise constructs from endpoint.
        """
        return _bucket_url(self.bucket_name) + object_name
    
    def upload_image_from_base64(
        self, 
        base64_data: str, 
        user_id: int
    ) -> UploadResult:
        """
        Upload an image from base64 encoded data.
        
        Args:
            base64_data: Base64 encoded image data (with or without data URL prefix)
            user_id: ID of the user uploading the image
            
        Returns:
            UploadResult with success status, object name, and stable reference
        """
        try:
            data = decode_image_base64(base64_data)
        except ValueError as exc:
            return UploadResult(success=False, error=str(exc))
        return self.upload_image_from_bytes(data, user_id)
    
    def upload_image_from_bytes(
        self,
        image_data: bytes,
        user_id: int,
        file_extension: Optional[str] = None,
        *,
        object_name: Optional[str] = None,
    ) -> UploadResult:
        """
        Upload an image from raw bytes.
        
        Args:
            image_data: Raw image bytes
            user_id: ID of the user uploading the image
            file_extension: Optional file extension (auto-detected if not provided)
            
        Returns:
            UploadResult with success status, object name, and stable reference
        """
        try:
            detected = image_extension(image_data)
            if file_extension and file_extension.lower().replace("jpeg", "jpg") != detected:
                raise ValueError("Image contents do not match the file extension.")
            file_extension = detected
            
            object_name = object_name or self.generate_object_name(user_id, file_extension)
            content_type = self._get_content_type(file_extension)
            
            data_stream = BytesIO(image_data)
            self.client.put_object(
                bucket_name=self.bucket_name,
                object_name=object_name,
                data=data_stream,
                length=len(image_data),
                content_type=content_type
            )
            
            url = self.get_public_url(object_name)
            logger.info(f"Uploaded image: {object_name} for user {user_id}")
            
            return UploadResult(
                success=True,
                object_name=object_name,
                url=url
            )
            
        except Exception as e:
            logger.error(f"Error uploading image: {e}")
            return UploadResult(
                success=False,
                error=str(e)
            )
    
    def delete_image(self, object_name: str) -> bool:
        """
        Delete an image from storage.
        
        Args:
            object_name: The object name/path in the bucket
            
        Returns:
            True if deleted successfully, False otherwise
        """
        try:
            self.client.remove_object(self.bucket_name, object_name)
            logger.info(f"Deleted image: {object_name}")
            return True
        except S3Error as e:
            logger.error(f"Error deleting image {object_name}: {e}")
            return False
    
    def image_exists(self, object_name: str) -> bool:
        """
        Check if an image exists in storage.
        
        Args:
            object_name: The object name/path in the bucket
            
        Returns:
            True if exists, False otherwise
        """
        try:
            self.client.stat_object(self.bucket_name, object_name)
            return True
        except S3Error:
            return False
    

# Lazy initialization to allow app to start without MinIO connection
_storage_service: Optional[StorageService] = None


def get_storage_service() -> StorageService:
    """
    Get the singleton storage service instance.
    
    Initializes the service on first call (lazy loading).
    """
    global _storage_service
    if _storage_service is None:
        _storage_service = StorageService()
    return _storage_service

