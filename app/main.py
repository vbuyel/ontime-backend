import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.api import scheduler
from app.api.deps import load_speech
from app.api.routers import (
    analytics,
    assistant,
    auth,
    cabinet_access,
    calendar,
    callbacks,
    catalog,
    client_account,
    clients,
    credentials,
    executions,
    integrations,
    market,
    media,
    nodes,
    org,
    personal_calendar,
    profiles,
    public,
    records,
    reviews,
    telegram,
    webhooks,
    workflows,
)
from app.config import settings
from app.domain.errors import DomainError


def load_speech_models() -> None:
    try:
        load_speech()
    except Exception:
        logging.exception("Speech models failed to load; voice calls will retry")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # warm the speech models in the background: a slow download must not keep the API offline
    threading.Thread(target=load_speech_models, daemon=True).start()
    jobs = scheduler.start() if settings.run_scheduler else None
    yield
    if jobs:
        jobs.shutdown()


app = FastAPI(title="OnTime", lifespan=lifespan)


@app.exception_handler(DomainError)
def domain_error(_: Request, error: DomainError) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status_code=error.status_code)


@app.exception_handler(RequestValidationError)
def validation_error(_: Request, __: RequestValidationError) -> JSONResponse:
    return JSONResponse({"detail": "Проверьте правильность заполнения полей"}, status_code=422)


@app.exception_handler(HTTPException)
def http_error(_: Request, error: HTTPException) -> JSONResponse:
    """Framework errors (unknown route, wrong method) with a Russian `detail`."""
    detail = "Не найдено" if error.status_code == 404 else "Запрос не поддерживается"
    return JSONResponse({"detail": detail}, status_code=error.status_code, headers=error.headers)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


for router in (
    auth.router,
    client_account.router,
    cabinet_access.router,
    calendar.router,
    personal_calendar.router,
    media.router,
    profiles.router,
    analytics.router,
    org.router,
    public.router,
    market.router,
    assistant.router,
    callbacks.router,
    clients.router,
    records.router,
    reviews.router,
    catalog.router,
    integrations.router,
    telegram.router,
    credentials.router,
    webhooks.router,
    nodes.router,
    workflows.router,
    executions.router,
):
    app.include_router(router, prefix="/api")
app.include_router(assistant.ws_router)
