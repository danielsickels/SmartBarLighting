from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.db.models.barcode_registry import BarcodeRegistry
from app.schemas.barcode import BarcodeRegistryCreate
from app.services.barcode import BarcodeService, CatalogConflict


@pytest.fixture
def sessions(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'catalog.sqlite'}")
    BarcodeRegistry.__table__.create(engine)
    try:
        yield sessionmaker(bind=engine)
    finally:
        engine.dispose()


def contribution(value, symbol, name):
    return BarcodeRegistryCreate(barcode=value, format=symbol, name=name)


def test_contributors_and_different_scan_formats_share_one_template(sessions):
    with sessions() as session:
        first = BarcodeService.register_barcode(session, contribution("01234558", "UPC_E", "Shared label"), 1)
        result = BarcodeService.register_barcode(session, contribution("0012345000058", "EAN_13", "My notes"), 2)
        assert (result.id, result.name, result.created_by_user_id) == (first.id, "Shared label", 1)
        lookup = BarcodeService.lookup_barcode(session, "https://b.example/01/00012345000058", "QR_CODE")
        assert lookup.found and lookup.data.id == first.id
        assert session.query(BarcodeRegistry).count() == 1


def test_equal_raw_text_can_represent_two_different_products(sessions):
    with sessions() as session:
        raw = "01000009"
        for symbol in ["UPC_E", "EAN_8"]:
            BarcodeService.register_barcode(session, contribution(raw, symbol, symbol), 1)
        assert session.query(BarcodeRegistry).count() == 2
        assert BarcodeService.lookup_barcode(session, raw, "UPC_E").data.name == "UPC_E"
        assert BarcodeService.lookup_barcode(session, raw, "EAN_8").data.name == "EAN_8"
        assert BarcodeService.lookup_barcode(session, raw).kind == "conflict"


def test_gs1_contribution_shares_only_the_product_id(sessions):
    gtin = "00012345000058"
    link = f"https://brand.example/01/{gtin}/10/LOT/21/SERIAL?tracking=item"
    with sessions() as db:
        first = BarcodeService.register_barcode(db, contribution(link, "QR_CODE", "Rye"), 1)
        assert first.barcode == first.gtin == gtin
        for value, fmt in [(link, None), (link, "QR_CODE"), ("012345000058", "UPC_A")]:
            assert BarcodeService.lookup_barcode(db, value, fmt).data.barcode == gtin
        assert db.query(BarcodeRegistry).filter_by(barcode=link).count() == 0


def test_upgrade_redacts_existing_item_links_and_preserves_conflicting_rows(sessions):
    from importlib import import_module
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    migration = import_module("migrations.versions.007_catalog_qr_identifiers")
    gtin = "00012345000058"
    with sessions.begin() as db:
        db.add_all([
            BarcodeRegistry(barcode="012345000058", gtin=gtin, name="Linear"),
            BarcodeRegistry(barcode=f"https://example.com/01/{gtin}/21/PRIVATE", name="Legacy link"),
            BarcodeRegistry(barcode="https://example.com/01/04006381333931?lot=SECRET",
                            gtin="04006381333931", name="QR first"),
        ])
        db.flush()
        with Operations.context(MigrationContext.configure(db.connection())):
            migration.upgrade()
        rows = db.query(BarcodeRegistry).order_by(BarcodeRegistry.id).all()
        assert [(r.barcode, r.gtin, r.needs_review) for r in rows] == [
            ("012345000058", gtin, True), (gtin, gtin, True),
            ("04006381333931", "04006381333931", False),
        ]


def test_legacy_codes_and_conflicts_remain_available_without_global_rewrites(sessions):
    with sessions() as session:
        session.add(BarcodeRegistry(barcode="01000009", name="Old eight-digit"))
        session.add_all([
            BarcodeRegistry(barcode=value, gtin="00012345000058", needs_review=True, name=name)
            for value, name in [("012345000058", "First"), ("0012345000058", "Second")]
        ])
        session.commit()
        assert BarcodeService.lookup_barcode(session, "01000009").data.name == "Old eight-digit"
        assert BarcodeService.lookup_barcode(session, "01000009", "UPC_E").kind == "conflict"
        assert BarcodeService.lookup_barcode(session, "012345000058").data.name == "First"
        assert BarcodeService.lookup_barcode(session, "0012345000058", "EAN_13").kind == "conflict"
        with pytest.raises(CatalogConflict):
            BarcodeService.register_barcode(session, contribution("01234558", "UPC_E", "Override"), 2)
        assert session.query(BarcodeRegistry).count() == 3


def test_concurrent_first_contributions_return_the_same_template(sessions):
    barrier = Barrier(2)

    # Make both contributors observe the same initial miss before either inserts.
    @event.listens_for(sessions.class_, "before_flush")
    def wait_until_both_are_ready(session, flush_context, instances):
        barrier.wait(timeout=5)

    def submit(user):
        with sessions() as session:
            entry = BarcodeService.register_barcode(session, contribution("012345000058", "UPC_A", f"Label {user}"), user)
            return entry.id, entry.name

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert len(set(pool.map(submit, [1, 2]))) == 1
    with sessions() as session:
        assert session.query(BarcodeRegistry).count() == 1


def test_rejected_scan_does_not_create_a_product(sessions):
    with sessions() as session:
        for symbol, raw in [("QR_CODE", "https://brand.example/news"), ("UPC_A", "012345000059")]:
            with pytest.raises(ValueError):
                BarcodeService.register_barcode(session, contribution(raw, symbol, "Any label"), 1)
        assert session.query(BarcodeRegistry).count() == 0


def test_migration_keeps_ambiguous_and_colliding_history(tmp_path):
    from importlib import import_module
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    migration = import_module("migrations.versions.005_catalog_gtin")
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.sqlite'}")
    try:
        with engine.begin() as db:
            db.exec_driver_sql("CREATE TABLE barcode_registry (id INTEGER PRIMARY KEY, barcode VARCHAR NOT NULL)")
            db.exec_driver_sql("CREATE UNIQUE INDEX ix_barcode_registry_barcode ON barcode_registry(barcode)")
            db.exec_driver_sql("INSERT INTO barcode_registry (barcode) VALUES (?)", [
                ("012345000058",), ("0012345000058",), ("01000009",), ("4006381333931",)
            ])
            with Operations.context(MigrationContext.configure(db)):
                migration.upgrade()
                rows = db.exec_driver_sql("SELECT gtin, needs_review FROM barcode_registry ORDER BY id").all()
                assert rows == [
                    ("00012345000058", 1), ("00012345000058", 1), (None, 0), ("04006381333931", 0)
                ]
                migration.downgrade()
                assert db.exec_driver_sql("SELECT count(*) FROM barcode_registry").scalar() == 4
    finally:
        engine.dispose()


def test_json_lookup_and_legacy_api_use_the_same_catalog(sessions):
    import asyncio
    from types import SimpleNamespace

    import httpx
    from fastapi import FastAPI
    from app.api.router import api_router
    from app.core.dependencies import get_current_user
    from app.db.session import get_db

    app = FastAPI()
    app.include_router(api_router)

    def database():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1)

    async def requests():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            scan = {"rawValue": "https://bar.example/01/00012345000058/10/AB", "format": "QR_CODE"}
            missing = (await client.post("/barcode/lookup", json=scan)).json()
            assert (missing["kind"], missing["gtin"], missing["found"]) == ("product", "00012345000058", False)
            created = await client.post("/barcode/register", json={"barcode": "012345000058", "name": "Rye"})
            assert created.status_code == 200
            assert (await client.post("/barcode/lookup", json=scan)).json()["data"]["id"] == created.json()["id"]
            assert (await client.get("/barcode/lookup/012345000058")).json()["data"]["name"] == "Rye"
            assert (await client.post("/barcode/register", json={
                "barcode": "https://bar.example/news", "format": "QR_CODE", "name": "Unknown"
            })).status_code == 422

    asyncio.run(requests())
