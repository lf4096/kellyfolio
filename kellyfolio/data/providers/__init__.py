"""Market-data providers and provider selection.

Two backends implement ``MarketDataProvider``:

* ``IbkrProvider``     — live/delayed quotes + history from a running TWS /
  IB Gateway (preferred when available).
* ``YFinanceProvider`` — free daily history and spot quotes; the fallback
  that needs no local broker software.

``select`` implements the shared auto-fallback policy used by both the CLI
and the web server.
"""

from __future__ import annotations

import logging

from kellyfolio import config
from kellyfolio.data.providers.base import Instrument, MarketDataProvider
from kellyfolio.data.providers.ibkr import IbkrProvider
from kellyfolio.data.providers.yahoo import YFinanceProvider

__all__ = [
	"Instrument",
	"MarketDataProvider",
	"IbkrProvider",
	"YFinanceProvider",
	"fetch_spots",
	"select",
	"close",
]

log = logging.getLogger(__name__)


def select(
	prefer: str = "auto",
	*,
	host: str | None = None,
	port: int | None = None,
	client_id: int | None = None,
	timeout: float = 4.0,
) -> tuple[MarketDataProvider, str]:
	"""Return (provider, label) for ``prefer`` ∈ {auto, ibkr, yfinance}.

	"auto" tries IBKR on the configured ports and falls back to yfinance;
	"ibkr" raises ConnectionError when no TWS / Gateway answers. Explicit
	``host`` / ``port`` / ``client_id`` override the environment defaults.
	"""
	if prefer == "yfinance":
		return YFinanceProvider(), "yfinance"

	if prefer == "ibkr":
		return _connect_ibkr(host, port, client_id, timeout)

	try:
		return _connect_ibkr(host, port, client_id, timeout)
	except ConnectionError as exc:
		log.info("IBKR unavailable, falling back to yfinance: %s", exc)
		return YFinanceProvider(), "yfinance (IBKR unavailable)"


def close(provider: MarketDataProvider) -> None:
	"""Close a provider if it holds a connection; never raises."""
	fn = getattr(provider, "close", None)
	if callable(fn):
		try:
			fn()
		except Exception as exc:
			log.debug("provider close failed: %s", exc)


def fetch_spots(
	provider: MarketDataProvider,
	instruments: list[Instrument],
) -> tuple[dict[str, float], list[str]]:
	"""Call ``provider.spot()``, then yfinance for anything still missing.

	Returns ``(spot_map, fallback_tickers)``. ``fallback_tickers`` lists
	tickers that came from yfinance (useful for surfacing in user-visible
	notes).
	"""
	if not instruments:
		return {}, []
	fetched = provider.spot(instruments)
	missing = [i for i in instruments if i.ticker not in fetched]
	fallback: list[str] = []
	if missing and not isinstance(provider, YFinanceProvider):
		yf = YFinanceProvider()
		yf_spots = yf.spot(missing)
		fallback = sorted(yf_spots)
		fetched.update(yf_spots)
	return fetched, fallback


def _connect_ibkr(
	host: str | None,
	port: int | None,
	client_id: int | None,
	timeout: float,
) -> tuple[IbkrProvider, str]:
	shown_host = host or config.IBKR_HOST
	ports = (port,) if port else config.IBKR_PORTS
	last_err: Exception | None = None
	for p in ports:
		try:
			provider = IbkrProvider(
				host=host, port=p, client_id=client_id, timeout=timeout,
			)
			return provider, f"ibkr ({shown_host})"
		except Exception as exc:
			log.debug("IBKR connect failed on %s:%d: %s", shown_host, p, exc)
			last_err = exc
	raise ConnectionError(
		f"could not connect to IBKR at {shown_host} on any of {ports} "
		f"(last error: {last_err})"
	)
