"""Composición ASGI del generador."""

from fastapi import FastAPI

from .api import configure_errors, health_router, router, sources_router
from .config import Settings, configured_token
from .store import Store


def create_app() -> FastAPI:
    settings = Settings.load()
    token = configured_token()
    app = FastAPI(title="Generador Quarto", version="0.1.0")
    app.state.settings = settings
    app.state.token = token
    app.state.store = Store(settings.data_dir)
    configure_errors(app)
    app.include_router(health_router)
    app.include_router(router)
    app.include_router(sources_router)
    return app
