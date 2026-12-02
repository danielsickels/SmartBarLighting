"""Upgrade a SQLite bar in one transaction, including pre-Alembic installations."""
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine

LEGACY_REVISIONS = (
    "000_initial",
    "001_convert_ingredients",
    "002_bottle_image_barcode",
    "003_minio_image_reference",
    "004_barcode_registry",
)
CONFIG_PATH = Path(__file__).resolve().parents[2] / "alembic.ini"


def config_for(connection):
    config = Config(str(CONFIG_PATH))
    config.attributes["connection"] = connection
    return config


def sqlite_schema(connection):
    """Compare structural metadata without depending on physical column/constraint order."""
    result = {}
    for name, ddl in connection.exec_driver_sql(
        "SELECT name, sql FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%' "
        "AND name != 'alembic_version'"
    ):
        columns = connection.exec_driver_sql(
            'SELECT name, upper(type), "notnull", dflt_value, pk, hidden '
            'FROM pragma_table_xinfo(?) ORDER BY name', (name,),
        ).all()
        foreign_keys = connection.exec_driver_sql(
            'SELECT "from", "table", "to", on_update, on_delete, "match", seq '
            'FROM pragma_foreign_key_list(?) ORDER BY "from", seq', (name,),
        ).all()
        indexes = []
        for index, unique, origin, partial in connection.exec_driver_sql(
            'SELECT name, "unique", origin, partial FROM pragma_index_list(?) ORDER BY name', (name,)
        ):
            keys = connection.exec_driver_sql(
                'SELECT name, "desc", coll FROM pragma_index_xinfo(?) WHERE key=1 ORDER BY seqno',
                (index,),
            ).all()
            indexes.append((index, unique, origin, partial, keys))
        # Historical tables have no CHECKs, generated expressions, or special table options.
        options = tuple(key for key in ("CHECK", "WITHOUT ROWID", " STRICT", "COLLATE") if key in ddl.upper())
        result[name] = (columns, foreign_keys, indexes, options)
    custom_objects = connection.exec_driver_sql(
        "SELECT name FROM sqlite_schema WHERE type IN ('view','trigger') ORDER BY name"
    ).all()
    if custom_objects:
        result["__views_and_triggers__"] = custom_objects
    return result


def identify_legacy_revision(connection, config):
    schema = sqlite_schema(connection)
    if not schema:
        return None
    # create_all could add the registry independently of bottle column upgrades.
    registry = schema.pop("barcode_registry", None)
    engine = create_engine("sqlite:///:memory:")
    matched = None
    try:
        with engine.begin() as reference:
            reference_config = config_for(reference)
            for revision in LEGACY_REVISIONS:
                command.upgrade(reference_config, revision)
                expected = sqlite_schema(reference)
                if revision == "004_barcode_registry":
                    if registry is not None and registry != expected["barcode_registry"]:
                        break
                    config.attributes["verified_legacy_registry"] = registry is not None
                    if matched:
                        return matched
                elif schema == expected:
                    matched = revision
                elif revision in ("002_bottle_image_barcode", "003_minio_image_reference"):
                    # Historical 001 left VARCHAR ingredients alone even on stamped databases.
                    cols, *rest = expected["recipes"]
                    expected["recipes"] = ([
                        (name, "VARCHAR" if name == "ingredients" else typ, *details)
                        for name, typ, *details in cols
                    ], *rest)
                    if schema == expected:
                        matched = revision
    finally:
        engine.dispose()
    raise RuntimeError(
        "Database schema does not match a known SmartBar revision. "
        "Inspect a backup before assigning an Alembic revision."
    )


def upgrade_database(url):
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            config = config_for(conn)
            if conn.dialect.name == "sqlite":
                # Serialize simultaneous starts and keep schema changes and stamps atomic.
                conn.exec_driver_sql("PRAGMA busy_timeout=60000")
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                versions = conn.exec_driver_sql(
                    "SELECT name FROM sqlite_schema WHERE name='alembic_version' AND type='table'"
                ).first()
                current = conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one_or_none() if versions else None
                if current is None or current in LEGACY_REVISIONS[:-1]:
                    revision = identify_legacy_revision(conn, config)
                    if current and not revision:
                        raise RuntimeError(f"Stamped database {current} has no application tables")
                    # An original 001 stamp could still describe the pre-JSON schema.
                    if current and LEGACY_REVISIONS.index(revision) < LEGACY_REVISIONS.index(current):
                        if (current, revision) != ("001_convert_ingredients", "000_initial"):
                            raise RuntimeError(f"Database reports {current}, but its schema matches {revision}")
                    if revision and revision != current:
                        command.stamp(config, revision)
            command.upgrade(config, "head")
    finally:
        engine.dispose()


if __name__ == "__main__":
    from app.core.settings import settings

    upgrade_database(settings.DATABASE_URL)
