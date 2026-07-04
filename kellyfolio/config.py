"""Runtime configuration, resolved from environment variables.

Every setting has a sensible default and can be overridden through a
``KELLYFOLIO_*`` environment variable — set in the shell or in a ``.env``
file in the working directory (see ``.env.example`` for the full list).
Secrets (the IBKR Flex token) ONLY come from the environment and are never
written to disk by the app.

Domain configuration — scenarios, Kelly fraction, leverage caps — does not
live here; it belongs to ``views.yaml`` (editable via the web UI).
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ENV_PREFIX = "KELLYFOLIO_"


def _env(name: str, default: str) -> str:
	return os.environ.get(ENV_PREFIX + name, "").strip() or default


def _env_ints(name: str, default: tuple[int, ...]) -> tuple[int, ...]:
	raw = os.environ.get(ENV_PREFIX + name, "").strip()
	if not raw:
		return default
	return tuple(int(p) for p in raw.split(",") if p.strip())


# --- storage ------------------------------------------------------------------
# All runtime state (account snapshots, views.yaml, run history, backups)
# lives under one directory, relative to the working directory by default.
DATA_DIR = Path(_env("DATA_DIR", "data"))

# --- Interactive Brokers Flex Web Service (account snapshots) ------------------
FLEX_BASE_URL = _env(
	"FLEX_BASE_URL",
	"https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService",
)
FLEX_API_VERSION = _env("FLEX_API_VERSION", "3")
FLEX_POLL_MAX_RETRIES = int(_env("FLEX_POLL_MAX_RETRIES", "12"))
FLEX_POLL_INTERVAL_SECONDS = int(_env("FLEX_POLL_INTERVAL_SECONDS", "5"))

# --- Interactive Brokers TWS / Gateway API (live spot prices, optional) --------
# Ports tried in order when connecting to a running TWS / IB Gateway. Standard
# defaults: 7496 (TWS live), 7497 (TWS paper), 4001 / 4002 (Gateway). If you
# changed the API socket port in TWS (Global Configuration -> API -> Settings
# -> Socket port), set KELLYFOLIO_IBKR_PORTS to a comma-separated list.
IBKR_HOST = _env("IBKR_HOST", "127.0.0.1")
IBKR_PORTS = _env_ints("IBKR_PORTS", (7496, 7497, 4001, 4002))
IBKR_CLIENT_ID = int(_env("IBKR_CLIENT_ID", "11"))

# --- web API -------------------------------------------------------------------
# Origins allowed to call the API (the Vite dev server by default).
CORS_ORIGINS = [
	o.strip()
	for o in _env("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
	if o.strip()
]


# --- secrets -------------------------------------------------------------------


def _require_secret(name: str) -> str:
	value = os.environ.get(ENV_PREFIX + name, "").strip()
	if not value:
		raise RuntimeError(
			f"Missing required secret '{ENV_PREFIX}{name}'. "
			f"Copy .env.example to .env and fill it in."
		)
	return value


def flex_credentials() -> tuple[str, str]:
	"""Return (token, query_id) for the Flex Web Service."""
	return _require_secret("FLEX_TOKEN"), _require_secret("FLEX_QUERY_ID")


def flex_configured() -> bool:
	"""Whether both Flex secrets are present (without revealing them)."""
	return all(
		os.environ.get(ENV_PREFIX + n, "").strip()
		for n in ("FLEX_TOKEN", "FLEX_QUERY_ID")
	)
