"""Historical account, inventory and recipe schema before JSON ingredients."""
from alembic import op
import sqlalchemy as sa

revision = "000_initial"
down_revision = None


def upgrade():
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("username", sa.String(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("hashed_password", sa.String(), nullable=False),
        sa.Column("is_admin", sa.Boolean()),
    )
    op.create_index("ix_users_id", "users", ["id"])
    op.create_index("ix_users_username", "users", ["username"], unique=True)
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    op.create_table(
        "spirit_types",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
    )
    op.create_index("ix_spirit_types_id", "spirit_types", ["id"])
    op.create_table(
        "recipes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("instructions", sa.String(), nullable=False),
        sa.Column("ingredients", sa.String()),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
    )
    op.create_index("ix_recipes_id", "recipes", ["id"])
    op.create_table(
        "recipes_to_spirits",
        sa.Column("spirit_type_id", sa.Integer(), sa.ForeignKey("spirit_types.id"), primary_key=True),
        sa.Column("recipe_id", sa.Integer(), sa.ForeignKey("recipes.id"), primary_key=True),
    )
    op.create_table(
        "bottles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("brand", sa.String()),
        sa.Column("flavor_profile", sa.String()),
        sa.Column("capacity_ml", sa.Integer()),
        sa.Column("spirit_type_id", sa.Integer(), sa.ForeignKey("spirit_types.id")),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
    )
    op.create_index("ix_bottles_id", "bottles", ["id"])
    op.create_index("ix_bottles_name", "bottles", ["name"])


def downgrade():
    for table in ("recipes_to_spirits", "bottles", "recipes", "spirit_types", "users"):
        op.drop_table(table)
