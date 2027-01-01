"""FastAPI application factory."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from mediamanager.config import Config
from mediamanager.settings import SETTINGS_FILE, load_settings

from .state import AppState

_DIR = Path(__file__).parent


@asynccontextmanager
async def _lifespan(app: FastAPI):
    yield
    if app.state.app_state.copy_job:
        app.state.app_state.copy_job.cancel()  # Or the server would wait for it to finish


def create_app(config: Config, settings_file: Path = SETTINGS_FILE) -> FastAPI:
    app = FastAPI(title="MediaManager Dashboard", lifespan=_lifespan)

    app.state.config = config
    app.state.settings_file = settings_file
    app.state.settings = load_settings(settings_file)
    app.state.app_state = AppState()
    app.state.templates = Jinja2Templates(directory=str(_DIR / "templates"))
    # Changes whenever a static file does, so browsers never reuse an outdated copy
    app.state.templates.env.globals["asset_version"] = max(
        f.stat().st_mtime_ns for f in (_DIR / "static").iterdir()
    )

    app.mount("/static", StaticFiles(directory=str(_DIR / "static")), name="static")

    from .routes import router
    app.include_router(router)

    return app
