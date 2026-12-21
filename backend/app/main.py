import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import settings
from app.routers import chat, clauses, contracts, health, risks, webhooks

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan: startup and shutdown events."""
    # Startup — ensure Pinecone index exists
    try:
        from app.services.vector_store import ensure_index_exists
        ensure_index_exists()
    except Exception as e:
        logger.warning("Pinecone index check failed (check credentials): %s", e)
    yield
    # Shutdown


app = FastAPI(
    title="Contract Intelligence API",
    description="AI-powered contract analysis with RAG, clause extraction, and risk detection.",
    version="1.0.0",
    lifespan=lifespan,
     redirect_slashes=False,
)

class CatchUnhandledErrorsMiddleware:
    """Turn unhandled exceptions into JSON 500s inside the CORS layer.

    Starlette sends unhandled errors to its outermost error middleware, which
    sits outside CORSMiddleware, so the browser gets a 500 with no CORS headers
    and the frontend only sees "Network Error". Catching them here keeps the
    CORS headers and lets the UI show the real message.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def send_wrapper(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            if response_started:
                raise
            logger.exception("Unhandled exception on %s %s", scope.get("method"), scope.get("path"))
            response = JSONResponse(
                status_code=500,
                content={"success": False, "error": {"code": "INTERNAL_ERROR", "message": str(exc)}},
            )
            await response(scope, receive, send)


# Added before CORSMiddleware so it runs inside it.
app.add_middleware(CatchUnhandledErrorsMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"success": False, "error": {"code": str(exc.status_code), "message": exc.detail}},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled exception on %s %s", request.method, request.url)
    return JSONResponse(
        status_code=500,
        content={"success": False, "error": {"code": "INTERNAL_ERROR", "message": str(exc)}},
    )


# Routers
app.include_router(health.router, prefix="/api/v1", tags=["health"])
app.include_router(contracts.router, prefix="/api/v1/contracts", tags=["contracts"])
app.include_router(chat.router, prefix="/api/v1/contracts", tags=["chat"])
app.include_router(clauses.router, prefix="/api/v1/contracts", tags=["clauses"])
app.include_router(risks.router, prefix="/api/v1/contracts", tags=["risks"])
app.include_router(webhooks.router, prefix="/api/v1/webhooks", tags=["webhooks"])
