"""Convert legacy ingredient text into structured ingredient lines."""
from migrations.ingredients import convert_ingredients, restore_text

revision = "001_convert_ingredients"
down_revision = "000_initial"


def upgrade():
    convert_ingredients()


def downgrade():
    restore_text()
