FROM python:3.11-slim

# Set work directory
WORKDIR /app

# Install Poetry
RUN pip install poetry

# Copy dependency files
COPY pyproject.toml poetry.lock /app/

# Install the dependency versions committed with the application
RUN poetry install --no-root

# Copy app source
COPY app/ /app/app
COPY alembic.ini /app/
COPY migrations/ /app/migrations/
COPY start-api.sh /usr/local/bin/start-api
ENTRYPOINT ["sh", "/usr/local/bin/start-api"]

# Expose port
EXPOSE 8000

# Run FastAPI
CMD ["poetry", "run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
