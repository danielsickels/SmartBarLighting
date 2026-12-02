"""Configure isolated dependencies before importing the application's settings."""
import os

os.environ.update(
    DATABASE_URL="sqlite:///:memory:",
    SECRET_KEY="test-key",
    H_ALGORITHM="HS256",
    OLLAMA_HOST="http://localhost:11434",
    OLLAMA_MODEL="test",
    MINIO_ENDPOINT="localhost:9000",
    MINIO_ACCESS_KEY="test",
    MINIO_SECRET_KEY="test-secret",
)
