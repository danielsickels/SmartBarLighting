#!/bin/sh
set -eu
cd "$(dirname "$0")"

# Create private development settings only on first use. Keep existing deployments intact.
umask 077
if [ ! -e .env ]; then
    admin_password=$(openssl rand -hex 32)
    (set -C; printf 'MINIO_ROOT_USER=smartbar-admin\nMINIO_ROOT_PASSWORD=%s\n' "$admin_password" > .env)
fi
if [ ! -e app/.env ]; then
    jwt_secret=$(openssl rand -hex 32)
    storage_password=$(openssl rand -hex 32)
    (set -C; cat > app/.env <<SETTINGS
DATABASE_URL=sqlite:///./bottles.db
SECRET_KEY=$jwt_secret
H_ALGORITHM=HS256
BACKEND_URL=http://localhost:8000
FRONTEND_URL=http://localhost:3000
OLLAMA_HOST=http://host.docker.internal:11434
OLLAMA_MODEL=ministral-3:8b
MINIO_ENDPOINT=minio:9000
MINIO_ACCESS_KEY=smartbar-photos
MINIO_SECRET_KEY=$storage_password
MINIO_BUCKET_NAME=bottle-images
MINIO_SECURE=false
SETTINGS
    )
fi
# Resolve the same environment Compose will use without evaluating a settings file as shell.
python3 - <<'PYTHON'
import os
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

settings = subprocess.check_output(
    ["docker", "compose", "--env-file", "app/.env", "--env-file", ".env", "config", "--environment"],
    text=True,
)
env = dict(line.split("=", 1) for line in settings.splitlines() if "=" in line)
historical_urls = {"sqlite:///./bottles.db", "sqlite:///bottles.db", "sqlite:////app/bottles.db"}
default_target = "sqlite:////var/lib/smartbar/bottles.db"
configured = env.get("DATABASE_URL")
target = env.get("COMPOSE_DATABASE_URL")
if configured not in historical_urls | {default_target} and not target:
    raise SystemExit("Custom DATABASE_URL detected. Set COMPOSE_DATABASE_URL and mount its database directory before starting.")

data_dir = Path(".smartbar-data")
data_dir.mkdir(mode=0o700, exist_ok=True)
source = Path("bottles.db")
destination = data_dir / "bottles.db"
if configured in historical_urls and (target or default_target) == default_target and source.is_file() and not destination.exists():
    with tempfile.NamedTemporaryFile(dir=data_dir) as tmp:
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as old:
            with closing(sqlite3.connect(tmp.name)) as new:
                old.backup(new)
        try:
            os.link(tmp.name, destination)  # Publish a complete snapshot exactly once.
            print("Copied the existing inventory to .smartbar-data/bottles.db.")
        except FileExistsError:
            pass  # A simultaneous startup already published its complete copy.
PYTHON

exec docker compose --env-file app/.env --env-file .env up --build "$@"
