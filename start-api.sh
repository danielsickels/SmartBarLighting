#!/bin/sh
set -eu

poetry run python -m app.db.migrate
exec "$@"
