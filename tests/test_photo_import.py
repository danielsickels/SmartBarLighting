import asyncio
import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.endpoints import bottle
from app.schemas.bottle_import import BottleImportRequest
from app.services import storage
from app.services.ollama import BottleAnalysisResult, BottleImportData, OllamaService


USER = SimpleNamespace(id=7)
OBJECT = "bottles/7/" + "a" * 32 + ".jpg"
JPEG = b"\xff\xd8\xff\xe0label-data"
ENCODED = base64.b64encode(JPEG).decode("ascii")


@pytest.mark.parametrize("body", [{}, {"object_name": OBJECT, "image_base64": ENCODED}])
def test_import_requires_one_image_source(body):
    with pytest.raises(ValidationError):
        BottleImportRequest(**body)


def test_upload_and_optional_analysis_share_one_object(monkeypatch):
    service = storage.StorageService.__new__(storage.StorageService)
    service.bucket_name = "photos"
    service.client = Mock()
    monkeypatch.setattr(storage, "get_storage_service", lambda: service)
    monkeypatch.setattr(service, "get_public_url", lambda name: "/photos/" + name)
    uploaded = service.upload_image_from_base64("data:image/jpeg;base64," + ENCODED, USER.id)
    assert uploaded.success
    assert service.client.put_object.call_args.kwargs["data"].getvalue() == JPEG
    response = service.client.get_object.return_value
    response.read.return_value = JPEG
    types = Mock(return_value=[SimpleNamespace(name="Rye Whiskey")])
    monkeypatch.setattr(bottle.SpiritTypeService, "get_spirit_types", types)
    analyze = AsyncMock(side_effect=[
        BottleAnalysisResult(success=False, error="Model unavailable"),
        BottleAnalysisResult(success=True, data=BottleImportData(name="Rye")),
    ])
    monkeypatch.setattr(bottle.ollama_service, "analyze_bottle_image", analyze)

    db = object()
    request = BottleImportRequest(object_name=uploaded.object_name)
    first = asyncio.run(bottle.import_bottle_from_image(request, db=db, current_user=USER))
    second = asyncio.run(bottle.import_bottle_from_image(request, db=db, current_user=USER))
    assert not first.success and second.name == "Rye"
    types.assert_called_with(db=db, user_id=USER.id)
    analyze.assert_awaited_with(ENCODED, ["Rye Whiskey"])
    service.client.put_object.assert_called_once()
    service.client.get_object.assert_called_with("photos", uploaded.object_name)
    assert response.close.call_count == response.release_conn.call_count == 2


def test_inline_import_reads_no_storage(monkeypatch):
    def unexpected_storage():
        pytest.fail("Legacy inline imports must work without MinIO")

    monkeypatch.setattr(storage, "get_storage_service", unexpected_storage)
    monkeypatch.setattr(bottle.SpiritTypeService, "get_spirit_types", Mock(return_value=[]))
    analyze = AsyncMock(return_value=BottleAnalysisResult(success=True, data=BottleImportData(brand="Rye Co.")))
    monkeypatch.setattr(bottle.ollama_service, "analyze_bottle_image", analyze)
    result = asyncio.run(bottle.import_bottle_from_image(
        BottleImportRequest(image_base64=ENCODED), db=object(), current_user=USER
    ))
    assert result.brand == "Rye Co."
    analyze.assert_awaited_once_with(ENCODED, [])


def test_foreign_photo_rejected_before_storage(monkeypatch):
    service = Mock()
    monkeypatch.setattr(storage, "get_storage_service", service)
    with pytest.raises(HTTPException) as error:
        asyncio.run(bottle.import_bottle_from_image(
            BottleImportRequest(object_name=OBJECT), db=object(), current_user=SimpleNamespace(id=8)
        ))
    assert error.value.status_code == 404
    service.assert_not_called()


def test_missing_photo_returns_the_same_not_found(monkeypatch):
    service = Mock()
    service.client.get_object.side_effect = storage.S3Error(
        response=None, code="NoSuchKey", message="missing", resource=OBJECT,
        request_id="request", host_id="host",
    )
    monkeypatch.setattr(storage, "get_storage_service", lambda: service)
    with pytest.raises(HTTPException) as error:
        asyncio.run(bottle.import_bottle_from_image(
            BottleImportRequest(object_name=OBJECT), db=object(), current_user=USER
        ))
    assert error.value.status_code == 404


def test_stored_image_read_is_bounded_and_closes(monkeypatch):
    monkeypatch.setattr(storage, "MAX_IMAGE_BYTES", 4)
    service = Mock()
    monkeypatch.setattr(storage, "get_storage_service", lambda: service)
    response = service.client.get_object.return_value
    response.read.return_value = JPEG[:5]
    with pytest.raises(ValueError, match="10 MiB"):
        storage.read_owned_bottle_image(OBJECT, USER.id)
    response.read.assert_called_once_with(5)
    response.close.assert_called_once()
    response.release_conn.assert_called_once()


def test_ollama_suggests_only_current_users_spirit_types():
    service = OllamaService.__new__(OllamaService)
    call = SimpleNamespace(function=SimpleNamespace(arguments={"name": "Rye", "spirit_type": "Whiskey"}))
    response = SimpleNamespace(message=SimpleNamespace(tool_calls=[call], content=""))
    service.call_with_retries = AsyncMock(return_value=(response, response))
    first = asyncio.run(service.analyze_bottle_image(ENCODED, ["Rye Whiskey", "Bourbon"]))
    second = asyncio.run(service.analyze_bottle_image(ENCODED, ["Whiskey"]))
    assert first.data.name == "Rye" and first.data.spirit_type is None
    assert second.data.spirit_type == "Whiskey"
    schemas = [
        args.kwargs["tools"][0]["function"]["parameters"]["properties"]["spirit_type"]["enum"]
        for args in service.call_with_retries.await_args_list
    ]
    assert schemas == [["Rye Whiskey", "Bourbon", ""], ["Whiskey", ""]]


def test_cleanup_only_after_last_committed_owned_reference(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.db.base import Base
    from app.db.models.bottle import Bottle
    from app.db.models.recipe import Recipe  # register the relationship target
    from app.schemas.bottle import BottleUpdate
    from app.services import bottle as service

    monkeypatch.setattr(storage.settings, "MINIO_PUBLIC_URL", "https://photos.example/minio")
    monkeypatch.setattr(storage.settings, "MINIO_BUCKET_NAME", "labels")
    api = Mock()
    monkeypatch.setattr(service, "get_storage_service", lambda: api)
    url = "https://photos.example/minio/labels/" + OBJECT
    external = "https://other.example/minio/labels/" + OBJECT
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        for bottle_id, owner in [(1, 7), (2, 7), (3, 8)]:
            db.add(Bottle(id=bottle_id, name="Rye", user_id=owner, image_url=url))
        db.commit()
        service.BottleService.update_bottle(db, 1, BottleUpdate(image_url=url), 7)
        with monkeypatch.context() as patch:
            patch.setattr(service.BottleService, "_process_image", lambda *_: None)
            with pytest.raises(ValueError, match="original photo was kept"):
                service.BottleService.update_bottle(db, 1, BottleUpdate(image_url="data:image/jpeg;base64,!"), 7)
            assert db.get(Bottle, 1).image_url == url

        # Another owner's legacy reference can be discarded but never authorizes deletion.
        service.BottleService.delete_bottle(db, 3, 8)
        service.BottleService.update_bottle(db, 1, BottleUpdate(image_url=external), 7)
        api.delete_image.assert_not_called()
        with monkeypatch.context() as patch:
            patch.setattr(db, "commit", Mock(side_effect=RuntimeError("commit failed")))
            with pytest.raises(RuntimeError):
                service.BottleService.delete_bottle(db, 2, 7)
            db.rollback()
            api.delete_image.assert_not_called()

        service.BottleService.delete_bottle(db, 2, 7)
        service.BottleService.delete_bottle(db, 1, 7)
        api.delete_image.assert_called_once_with(OBJECT)
    engine.dispose()


@pytest.mark.parametrize("url", [
    "https://unrelated.example/labels/" + OBJECT,
    "https://photos.example/labels-mirror/" + OBJECT,
    "https://photos.example/labels/" + OBJECT.replace("bottles/7/", "bottles/70/"),
    "https://photos.example/labels/" + OBJECT + "?extra",
])
def test_legacy_url_never_authorizes_object_deletion(monkeypatch, url):
    monkeypatch.setattr(storage.settings, "MINIO_PUBLIC_URL", "https://photos.example")
    monkeypatch.setattr(storage.settings, "MINIO_BUCKET_NAME", "labels")
    assert storage.owned_object_from_url(url, 7) is None


def test_private_image_display_and_roundtrip(monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    from jose import jwt

    reference = storage._bucket_url(storage.settings.MINIO_BUCKET_NAME) + OBJECT
    assert storage.photo_display_url(reference, 8, "https://api.example") is None
    display = storage.photo_display_url(reference, 7, "https://api.example")
    ticket = parse_qs(urlsplit(display).query)["ticket"][0]
    assert storage.resolve_photo_reference(display, 7) == reference
    with pytest.raises(ValueError):
        storage.resolve_photo_reference(display, 8)
    with pytest.raises(ValueError):
        storage.resolve_photo_reference(reference, 8)
    read = Mock()
    read.return_value.stream.return_value = iter([JPEG])
    monkeypatch.setattr(bottle, "open_owned_bottle_image", read)
    response = bottle.read_photo(ticket)
    assert response.media_type == "image/jpeg"
    read.assert_called_once_with(OBJECT, 7)

    claims = jwt.get_unverified_claims(ticket)
    claims["exp"] = 1
    expired = jwt.encode(claims, storage.settings.SECRET_KEY, algorithm=storage.settings.H_ALGORITHM)
    # Only authenticated writes by the owner may use an expired ticket as an ID.
    assert storage.resolve_photo_reference(display.replace(ticket, expired), 7) == reference
    for invalid in (expired, ticket[:-10], "invalid"):
        with pytest.raises(HTTPException) as err:
            bottle.read_photo(invalid)
        assert err.value.status_code == 403
    read.assert_called_once()
