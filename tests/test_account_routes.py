import asyncio

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.dependencies import get_current_user
from app.db.base import Base
from app.db.models.bottle import Bottle
from app.db.models.recipe import Recipe
from app.db.models.spirit_type import SpiritType
from app.db.models.user import User
from app.db.session import get_db
from app.main import app


def test_item_routes_and_bottle_filter_are_account_scoped():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as db:
        for i in (1, 2):
            db.add(User(id=i, email=f"{i}@example.com", username=f"user{i}", hashed_password="test"))
            db.add(SpiritType(id=i, name="Rye", user_id=i))
            db.add(Recipe(id=i, name="Manhattan", instructions="Stir", user_id=i))
            db.add(Bottle(id=i, name="Rye", spirit_type_id=i, user_id=i))
        db.add(SpiritType(id=3, name="Gin", user_id=1))
        db.add(Bottle(id=3, name="Gin", spirit_type_id=3, user_id=1))

    def session_override():
        with sessions() as session:
            yield session

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/recipes/1")).status_code == 200
            assert (await client.get("/recipes/2")).status_code == 404
            assert (await client.put("/recipes/2", json={"name": "Other"})).status_code == 404
            assert (await client.get("/spirit_types/2")).status_code == 404
            assert (await client.put("/spirit_types/2", json={"name": "Other"})).status_code == 404
            assert (await client.delete("/spirit_types/2")).status_code == 404
            assert (await client.get("/spirit_types/1")).json()["name"] == "Rye"
            assert (await client.put("/spirit_types/1", json={"name": "Rye Whiskey"})).status_code == 200
            assert sorted(row["id"] for row in (await client.get("/bottles")).json()) == [1, 3]
            assert [row["id"] for row in (await client.get("/bottles?spirit_type_id=1")).json()] == [1]
            assert (await client.get("/bottles?spirit_type_id=2")).json() == []
            assert (await client.delete("/spirit_types/1")).status_code == 409
            # Create an unused owned type so deletion doesn't change any bottle relationships.
            added = await client.post("/spirit_types", json={"name": "Unused"})
            assert added.status_code == 200
            assert (await client.delete(f"/spirit_types/{added.json()['id']}")).status_code == 200

    app.dependency_overrides[get_db] = session_override
    app.dependency_overrides[get_current_user] = lambda: User(id=1)
    try:
        asyncio.run(exercise())
    finally:
        del app.dependency_overrides[get_current_user]
        del app.dependency_overrides[get_db]
        engine.dispose()
