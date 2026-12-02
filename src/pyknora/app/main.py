"""应用工厂与生命周期。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from pyknora.app.container import build_container
from pyknora.app.error_handlers import register_error_handlers
from pyknora.app.routers import api_router
from pyknora.settings import Settings, get_settings
from pyknora.shared.web.request_context import REQUEST_ID_HEADER, resolve_request_id


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    container = build_container(settings)
    app.state.container = container
    app.state.engine = container.engine
    app.state.session_factory = container.session_factory
    try:
        yield
    finally:
        await container.engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(
        title="PyKnora API",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = settings
    register_error_handlers(app)
    app.include_router(api_router)

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        rid = resolve_request_id(request)
        request.state.request_id = rid
        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = str(rid)
        return response

    return app


app = create_app()
