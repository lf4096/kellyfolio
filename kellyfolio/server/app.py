"""FastAPI application factory and instance.

Run locally:
	kellyfolio serve --reload
	# or: uvicorn kellyfolio.server.app:app --reload --port 8000

The API is unauthenticated and intended for localhost use only — do not
expose it to untrusted networks.
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from kellyfolio import __version__, config
from kellyfolio.server.routes import (
	correlation,
	explain,
	health,
	positions,
	runs,
	settings,
	views,
)

app = FastAPI(
	title="kellyfolio",
	description="Portfolio optimizer: market views in, Kelly-optimal position sizes out",
	version=__version__,
)

# Defaults allow the Vite dev server; override via KELLYFOLIO_CORS_ORIGINS.
app.add_middleware(
	CORSMiddleware,
	allow_origins=config.CORS_ORIGINS,
	allow_methods=["*"],
	allow_headers=["*"],
)

app.include_router(health.router, prefix="/api")
app.include_router(positions.router, prefix="/api")
app.include_router(views.router, prefix="/api")
app.include_router(runs.router, prefix="/api")
app.include_router(explain.router, prefix="/api")
app.include_router(correlation.router, prefix="/api")
app.include_router(settings.router, prefix="/api")
