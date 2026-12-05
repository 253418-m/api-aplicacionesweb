"""Composición ASGI del servicio independiente."""

from fastapi import FastAPI

from .api import configure, router


def create_app() -> FastAPI:
    app = FastAPI(title="Agente de revisión editorial")
    configure(app)
    app.include_router(router)
    return app
