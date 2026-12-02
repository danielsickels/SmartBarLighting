"""Shared by the initial conversion and reconciliation of old stamped databases."""
import json

from alembic import op
import sqlalchemy as sa


def ingredient_lines(raw):
    try:
        value = json.loads(raw)
    except ValueError:
        value = raw
    if value is None:
        return None
    if isinstance(value, list) and all(
        isinstance(line, dict) and all(isinstance(line.get(k), str) for k in ("name", "quantity", "unit"))
        for line in value
    ):
        return value
    if not isinstance(value, str):
        raise ValueError("Unsupported ingredient structure")
    lines = []
    # The historical editor serialized each entry as 'name - measurement'.
    for part in value.split(","):
        name, _, measurement = part.strip().partition(" - ")
        quantity, _, unit = measurement.strip().partition(" ")
        if name:
            lines.append({"name": name, "quantity": quantity, "unit": unit})
    return lines


def convert_ingredients():
    conn = op.get_bind()
    columns = sa.inspect(conn).get_columns("recipes")
    existing_type = next(col["type"] for col in columns if col["name"] == "ingredients")
    needs_column_change = not isinstance(existing_type, sa.JSON)
    target = "ingredients_json" if needs_column_change else "ingredients"
    if needs_column_change:
        op.add_column("recipes", sa.Column(target, sa.JSON()))
    for recipe_id, raw in conn.execute(sa.text("SELECT id, ingredients FROM recipes WHERE ingredients IS NOT NULL")):
        try:
            lines = ingredient_lines(raw)
        except ValueError as exc:
            raise ValueError(f"Cannot convert ingredients in recipe {recipe_id}") from exc
        encoded = json.dumps(lines, ensure_ascii=False)
        if not needs_column_change:
            try:
                if json.loads(raw) == lines:
                    continue
            except ValueError:
                pass
        conn.execute(sa.text(f"UPDATE recipes SET {target} = :data WHERE id = :id"),
                     {"data": encoded, "id": recipe_id})
    if needs_column_change:
        # SQLite CAST(... AS JSON) converts text to a number. Swap columns without casting.
        op.drop_column("recipes", "ingredients")
        op.execute("ALTER TABLE recipes RENAME COLUMN ingredients_json TO ingredients")


def restore_text():
    # Structured JSON is also valid text for old clients and preserves all measurements.
    op.add_column("recipes", sa.Column("ingredients_text", sa.String()))
    op.execute("UPDATE recipes SET ingredients_text = ingredients")
    op.drop_column("recipes", "ingredients")
    op.execute("ALTER TABLE recipes RENAME COLUMN ingredients_text TO ingredients")
