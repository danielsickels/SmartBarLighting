import json

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.script import ScriptDirectory

from app.db.migrate import config_for, upgrade_database


def test_blank_upgrade_is_repeatable(tmp_path):
    url = f"sqlite:///{tmp_path / 'empty.db'}"
    upgrade_database(url)
    upgrade_database(url)
    engine = sa.create_engine(url)
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == (
            ScriptDirectory.from_config(config_for(conn)).get_current_head()
        )
        assert {"users", "recipes_to_spirits", "bottles", "barcode_registry"} <= set(
            sa.inspect(conn).get_table_names()
        )
    engine.dispose()


@pytest.mark.parametrize(("revision", "stamp"), [
    ("000_initial", None),
    ("004_barcode_registry", None),
    ("004_barcode_registry", "001_convert_ingredients"),
])
def test_legacy_inventory_survives_adoption(tmp_path, revision, stamp):
    url = f"sqlite:///{tmp_path / 'legacy.db'}"
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        command.upgrade(config_for(conn), revision)
        if stamp:
            # Old deployments could retain an early stamp after create_all added the registry.
            conn.exec_driver_sql("UPDATE alembic_version SET version_num=?", (stamp,))
        else:
            conn.exec_driver_sql("DROP TABLE alembic_version")
        conn.exec_driver_sql("INSERT INTO users (id,username,email,hashed_password) VALUES (7,'a','a@b.co','x')")
        conn.exec_driver_sql("INSERT INTO spirit_types (id,name,user_id) VALUES (9,'Gin',7)")
        conn.exec_driver_sql("INSERT INTO bottles (id,name,user_id,spirit_type_id) VALUES (10,'Gin',7,9)")
        text = [{"name": "Gin", "quantity": "2", "unit": "oz"}]
        ingredients = json.dumps(text) if revision == "004_barcode_registry" else "Gin - 2 oz"
        conn.exec_driver_sql("INSERT INTO recipes (id,name,instructions,ingredients,user_id) VALUES (11,'R','Stir',?,7)", (ingredients,))
        conn.exec_driver_sql("INSERT INTO recipes_to_spirits VALUES (9,11)")
        if revision == "004_barcode_registry":
            conn.exec_driver_sql("INSERT INTO barcode_registry (id,barcode,name) VALUES (12,'012345000058','Gin')")
    upgrade_database(url)
    upgrade_database(url)
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT id, user_id, spirit_type_id FROM bottles").one() == (10, 7, 9)
        assert conn.exec_driver_sql("SELECT * FROM recipes_to_spirits").one() == (9, 11)
        assert json.loads(conn.exec_driver_sql("SELECT ingredients FROM recipes WHERE id=11").scalar_one()) == text
        if revision == "004_barcode_registry":
            assert conn.exec_driver_sql("SELECT id,barcode,name FROM barcode_registry").one() == (12, "012345000058", "Gin")
    engine.dispose()


def test_mismatched_schema_is_left_unstamped(tmp_path):
    url = f"sqlite:///{tmp_path / 'unknown.db'}"
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE bottles (id INTEGER PRIMARY KEY, custom TEXT)")
        conn.exec_driver_sql("INSERT INTO bottles VALUES (1, 'preserve')")
    with pytest.raises(RuntimeError, match="does not match"):
        upgrade_database(url)
    with engine.connect() as conn:
        assert sa.inspect(conn).get_table_names() == ["bottles"]
        assert conn.exec_driver_sql("SELECT * FROM bottles").one() == (1, "preserve")
    engine.dispose()

def test_migration_failure_rolls_back_the_stamp_and_partial_conversion(tmp_path):
    url = f"sqlite:///{tmp_path / 'invalid-data.db'}"
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        command.upgrade(config_for(conn), "000_initial")
        conn.exec_driver_sql("DROP TABLE alembic_version")
        conn.exec_driver_sql("INSERT INTO users (id,username,email,hashed_password) VALUES (7,'a','a@b.co','x')")
        conn.exec_driver_sql(
            "INSERT INTO recipes (id,name,instructions,ingredients,user_id) VALUES (1,'A','Stir',?,7), (2,'B','Stir',?,7)",
            ("Gin - 2 oz", '{"unrecognized": true}'),
        )
    with pytest.raises(ValueError, match="recipe 2"):
        upgrade_database(url)
    with engine.connect() as conn:
        assert "alembic_version" not in sa.inspect(conn).get_table_names()
        assert "ingredients_json" not in {c["name"] for c in sa.inspect(conn).get_columns("recipes")}
        assert conn.exec_driver_sql("SELECT ingredients FROM recipes WHERE id=1").scalar_one() == "Gin - 2 oz"
    engine.dispose()
