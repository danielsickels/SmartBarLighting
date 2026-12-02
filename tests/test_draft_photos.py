import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from jose import jwt
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from app.api.endpoints import bottle as routes
from app.api.router import api_router
from app.core.dependencies import get_current_user
from app.db.base import Base
from app.db.session import get_db
from app.db.models.bottle import Bottle
from app.db.models.draft_photo import DraftPhoto
from app.db.models.spirit_type import SpiritType
from app.db.models.user import User
from app.schemas.bottle import BottleCreate
from app.services import bottle, draft_photos, storage


PHOTO = base64.b64encode(b"\xff\xd8\xff\xe0test-photo").decode()
USER = SimpleNamespace(id=7)


@pytest.fixture
def inventory(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'bar.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as db:
        db.add(User(id=7, username="owner", email="owner@example.com", hashed_password="test"))
        db.add(SpiritType(id=1, name="Gin", user_id=7))
    service = storage.StorageService.__new__(storage.StorageService)
    service.bucket_name = storage.settings.MINIO_BUCKET_NAME
    service.client = Mock()
    monkeypatch.setattr(bottle, "get_storage_service", lambda: service)
    monkeypatch.setattr(draft_photos, "get_storage_service", lambda: service)
    yield sessions, service
    engine.dispose()


def test_private_upload_save_and_display_via_api(inventory, monkeypatch):
    sessions, service = inventory
    source = service.client.get_object.return_value
    source.stream.return_value = iter([base64.b64decode(PHOTO)])
    monkeypatch.setattr(storage, "get_storage_service", lambda: service)
    monkeypatch.setattr(storage.settings, "BACKEND_URL", "http://test")
    app = FastAPI()
    app.include_router(api_router)

    def database():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_user] = lambda: USER

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            upload = await client.post("/bottles/upload-image", json={"image_base64": PHOTO})
            assert upload.status_code == 200 and upload.json()["success"]
            link = upload.json()["url"]
            assert link.startswith("http://test/bottles/photos/read?ticket=")
            saved = await client.post("/bottles", json={"spirit_type_id": 1, "name": "Gin", "image_url": link})
            assert saved.status_code == 200
            bottle_id = saved.json()["id"]
            stored = await client.get(f"/bottles/{bottle_id}")
            display = await client.get(stored.json()["image_url"])
            assert display.status_code == 200 and display.content == base64.b64decode(PHOTO)
            source.close.assert_called_once()
            source.release_conn.assert_called_once()
            with sessions() as db:
                assert db.get(Bottle, bottle_id).image_url == service.get_public_url(upload.json()["object_name"])

    asyncio.run(exercise())


def test_create_rejects_failed_inline_upload(inventory):
    sessions, service = inventory
    service.client.put_object.side_effect = RuntimeError("backend offline")
    with sessions() as db:
        payload = BottleCreate(name="Gin", spirit_type_id=1, image_url=PHOTO)
        with pytest.raises(HTTPException) as error:
            routes.create_bottle(payload, request=Mock(), db=db, current_user=USER)
        assert error.value.status_code == 503
        assert db.scalar(select(func.count()).select_from(Bottle)) == 0
        # Track uncertain PUTs; a timeout might have followed a successful write.
        assert db.scalar(select(func.count()).select_from(DraftPhoto)) == 1


def test_adoption_is_atomic_with_bottle_and_survives_sweeps(inventory):
    sessions, service = inventory
    with sessions() as db:
        uploaded = bottle.BottleService.upload_bottle_image(PHOTO, USER.id, db)
        assert uploaded.success
        payload = BottleCreate(name="Gin", spirit_type_id=1, image_url=uploaded.url)
        # Rolling back a failed save restores the draft for another attempt.
        draft_photos.adopt_photo(db, uploaded.object_name, uploaded.url, USER.id)
        db.rollback()
        assert db.get(DraftPhoto, uploaded.object_name) is not None
        saved = bottle.BottleService.create_bottle(db, payload, USER.id)
        assert saved.image_url == uploaded.url
        assert db.get(DraftPhoto, uploaded.object_name) is None
    draft_photos.cleanup_expired_photos(sessions)
    service.client.remove_object.assert_not_called()


def test_expired_display_ticket_can_save_an_active_draft(inventory):
    sessions, _ = inventory
    with sessions() as db:
        uploaded = bottle.BottleService.upload_bottle_image(PHOTO, USER.id, db)
        expired = jwt.encode(
            {"aud": storage.PHOTO_AUDIENCE, "sub": str(USER.id), "key": uploaded.object_name, "exp": 1},
            storage.settings.SECRET_KEY, algorithm=storage.settings.H_ALGORITHM,
        )
        with pytest.raises(ValueError):
            storage.decode_photo_ticket(expired)
        url = f"https://api.example{storage.PHOTO_READ_PATH}?ticket={expired}"
        saved = bottle.BottleService.create_bottle(
            db, BottleCreate(name="Gin", spirit_type_id=1, image_url=url), USER.id,
        )
        assert saved.image_url == uploaded.url
        assert db.get(DraftPhoto, uploaded.object_name) is None


@pytest.mark.parametrize("value", ["relative.jpg", "/folder/" + "z" * 128 + ".png"])
def test_relative_image_references_remain_usable(value, inventory):
    sessions, service = inventory
    with sessions() as db:
        payload = BottleCreate(name="Gin", spirit_type_id=1, image_url=value)
        assert bottle.BottleService.create_bottle(db, payload, USER.id).image_url == value
        service.client.put_object.assert_not_called()


def test_invalid_inline_image_does_not_become_a_stored_bottle(inventory):
    sessions, service = inventory
    with sessions() as db:
        payload = BottleCreate(name="Gin", spirit_type_id=1, image_url="data:image/png;base64,!")
        with pytest.raises(HTTPException) as error:
            routes.create_bottle(payload, request=Mock(), db=db, current_user=USER)
        assert error.value.status_code == 400
        assert db.scalar(select(func.count()).select_from(Bottle)) == 0
        service.client.put_object.assert_not_called()


def test_sweeper_retries_abandoned_upload_and_rejects_stale_save(inventory, monkeypatch):
    sessions, service = inventory
    with sessions() as db:
        orphan = bottle.BottleService.upload_bottle_image(PHOTO, USER.id, db)
        live = bottle.BottleService.upload_bottle_image(PHOTO, USER.id, db)
        db.get(DraftPhoto, orphan.object_name).expires_at = 1
        db.commit()
    remove = Mock(side_effect=[False, True])
    monkeypatch.setattr(service, "delete_image", remove)
    draft_photos.cleanup_expired_photos(sessions)
    with sessions() as db:
        assert db.get(DraftPhoto, orphan.object_name) is not None
    draft_photos.cleanup_expired_photos(sessions)
    with sessions() as db:
        assert db.get(DraftPhoto, orphan.object_name) is None
        assert db.get(DraftPhoto, live.object_name) is not None
        expired = BottleCreate(name="Gin", spirit_type_id=1, image_url=orphan.url)
        with pytest.raises(HTTPException) as error:
            routes.create_bottle(expired, request=Mock(), db=db, current_user=USER)
        assert error.value.status_code == 409
        assert error.value.detail["code"] == "photo_expired"
    assert [call.args for call in remove.call_args_list] == [(orphan.object_name,)] * 2


def test_sweep_cannot_remove_an_upload_being_adopted(inventory, monkeypatch):
    sessions, service = inventory
    with sessions() as writer:
        uploaded = bottle.BottleService.upload_bottle_image(PHOTO, USER.id, writer)
        expiry = writer.get(DraftPhoto, uploaded.object_name).expires_at
        draft_photos.adopt_photo(writer, uploaded.object_name, uploaded.url, USER.id)
        writer.add(Bottle(name="Gin", user_id=USER.id, spirit_type_id=1, image_url=uploaded.url))
        # The sweeper sees the old committed draft while the bottle save
        # holds an uncommitted adoption that started just before expiry.
        monkeypatch.setattr(draft_photos, "time", SimpleNamespace(time=lambda: expiry + 1))
        attempting_claim = Event()
        engine = writer.get_bind()

        def watch_claim(conn, cursor, statement, params, context, many):
            if statement.startswith("UPDATE draft_photos"):
                attempting_claim.set()

        event.listen(engine, "before_cursor_execute", watch_claim)
        try:
            with ThreadPoolExecutor(max_workers=1) as executor:
                sweep = executor.submit(draft_photos.cleanup_expired_photos, sessions)
                assert attempting_claim.wait(timeout=3)
                writer.commit()
                sweep.result(timeout=5)
        finally:
            event.remove(engine, "before_cursor_execute", watch_claim)
        assert writer.scalar(select(Bottle.image_url)) == uploaded.url
        service.client.remove_object.assert_not_called()
