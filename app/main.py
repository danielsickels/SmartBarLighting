import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from app.api.router import api_router
from app.core.settings import settings
from app.services.draft_photos import cleanup_expired_photos
from app.services.storage import PHOTO_READ_PATH


def redact_photo_ticket(record: logging.LogRecord) -> bool:
    # Uvicorn logs (client, method, path with query, HTTP version, status).
    if isinstance(record.args, tuple) and len(record.args) == 5:
        client, method, target, version, status = record.args
        if isinstance(target, str) and target.partition("?")[0].endswith(PHOTO_READ_PATH):
            record.args = (client, method, target.partition("?")[0], version, status)
    return True


logging.getLogger("uvicorn.access").addFilter(redact_photo_ticket)


async def sweep_draft_photos():
    while True:
        try:
            await asyncio.to_thread(cleanup_expired_photos)
        except Exception:
            logging.getLogger(__name__).exception("Could not check for expired bottle photos")
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(app):
    sweeper = asyncio.create_task(sweep_draft_photos())
    try:
        yield
    finally:
        sweeper.cancel()
        with suppress(asyncio.CancelledError):
            await sweeper


app = FastAPI(lifespan=lifespan)

allowed_origins = [
    origin for origin in [
        settings.FRONTEND_URL,  # Development: http://localhost:3000
        "https://barapp.dannysickels.com",  # Production frontend
    ] if origin is not None
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,  # Only allow specific origins
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],  # Explicitly allow these methods
    allow_headers=["Content-Type", "Authorization"],  # Explicitly allow these headers
)

# Include the API router
app.include_router(api_router)

# Add middleware to log requests and responses
@app.middleware("http")
async def log_requests(request: Request, call_next):
    try:
        print(f"Incoming request: {request.method} {request.url.path}")
        response = await call_next(request)
        print(f"Response status: {response.status_code}")
        return response
    except Exception as e:
        print(f"Error processing request: {request.method} {request.url.path}, Error: {e}")
        raise e

@app.get("/")
def read_root():
    return {"message": "Welcome to the Bottle API"}
