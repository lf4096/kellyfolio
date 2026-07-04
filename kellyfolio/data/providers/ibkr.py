"""IBKR TWS API backend via ib_async.

Requires TWS or IB Gateway running locally with API access enabled. Host,
candidate ports and client id default to the ``KELLYFOLIO_IBKR_*``
environment configuration.
"""

from __future__ import annotations

import logging
import math

import pandas as pd
from ib_async import IB, Stock

from kellyfolio import config
from kellyfolio.data.providers.base import Instrument

log = logging.getLogger(__name__)

# Exchanges that should route through IBKR's SMART aggregator.
_US_EXCHANGES = {
	"NASDAQ", "NYSE", "AMEX", "BATS", "ARCA", "NYSEARCA", "IEX",
	"PINK", "OTCBB", "ISLAND", "NYSEAMERICAN",
}


class IbkrProvider:
	"""Fetch market data from a running TWS / IB Gateway instance."""

	def __init__(
		self,
		*,
		host: str | None = None,
		port: int = 7496,
		client_id: int | None = None,
		timeout: float = 8.0,
	) -> None:
		host = host or config.IBKR_HOST
		client_id = client_id if client_id is not None else config.IBKR_CLIENT_ID
		self.ib = IB()
		log.info("connecting to IBKR at %s:%d (clientId=%d)", host, port, client_id)
		# readonly=True skips the order-subscription handshake on connect:
		# only market data is needed, orders are never placed, and skipping
		# that subscription removes "open orders request timed out" warnings.
		self.ib.connect(host, port, clientId=client_id, timeout=timeout, readonly=True)
		# 3 = delayed-frozen. Falls back to delayed (~15-20 min) data when the
		# account has no real-time subscription for the requested instrument.
		# Live-subscribed instruments still return live data; this just avoids
		# the "Error 10089: subscription required" failures on others.
		self.ib.reqMarketDataType(3)
		log.info("connected; server version %s", self.ib.client.serverVersion())

	def history(self, instruments: list[Instrument], days: int) -> pd.DataFrame:
		if not instruments:
			return pd.DataFrame()

		duration = _duration_str(days)
		series: dict[str, pd.Series] = {}

		for inst in instruments:
			try:
				contract = _to_contract(inst)
				qualified = self.ib.qualifyContracts(contract)
				if not qualified:
					log.warning("IBKR could not qualify contract: %s", inst)
					continue
				bars = self.ib.reqHistoricalData(
					qualified[0],
					endDateTime="",
					durationStr=duration,
					barSizeSetting="1 day",
					whatToShow="TRADES",
					useRTH=True,
					formatDate=1,
				)
				if not bars:
					log.warning("IBKR returned no bars for %s", inst.ticker)
					continue
				series[inst.ticker] = pd.Series(
					{pd.Timestamp(b.date): b.close for b in bars},
					name=inst.ticker,
				)
			except Exception as exc:
				log.warning("IBKR history failed for %s: %s", inst.ticker, exc)

		if not series:
			return pd.DataFrame()
		return pd.concat(series.values(), axis=1)

	def spot(self, instruments: list[Instrument]) -> dict[str, float]:
		"""One-shot snapshot price per instrument via ``reqTickers``.

		Tries ``marketPrice()``, then last, then close, then bid/ask midpoint.
		Returns a NaN-free dict; instruments with no usable quote are omitted.
		"""
		if not instruments:
			return {}

		# Qualify all contracts in one batch so reqTickers gets resolved conids.
		contracts = [_to_contract(inst) for inst in instruments]
		try:
			self.ib.qualifyContracts(*contracts)
		except Exception as exc:
			log.warning("IBKR contract qualification failed: %s", exc)
			return {}

		# Pair instruments with their contracts, dropping any that failed.
		paired: list[tuple[Instrument, object]] = []
		for inst, c in zip(instruments, contracts):
			if not _conid_set(c):
				continue
			paired.append((inst, c))

		out: dict[str, float] = {}
		try:
			tickers = self.ib.reqTickers(*(c for _, c in paired))
		except Exception as exc:
			log.warning("IBKR reqTickers failed: %s", exc)
			return {}

		for (inst, _), tk in zip(paired, tickers):
			price = _pick_price(tk)
			if price is not None:
				out[inst.ticker] = price
		return out

	def close(self) -> None:
		if self.ib.isConnected():
			self.ib.disconnect()

	def __enter__(self) -> "IbkrProvider":
		return self

	def __exit__(self, *_exc) -> None:
		self.close()


def _to_contract(inst: Instrument) -> Stock:
	exch = (inst.exchange or "").upper()
	# US listings route through SMART; primary exchange is auto-resolved.
	if exch in _US_EXCHANGES or exch == "":
		ibkr_exch = "SMART"
	else:
		ibkr_exch = exch  # SEHK, SGX, TSE, etc. pass through unchanged.
	return Stock(inst.ticker, ibkr_exch, inst.currency or "USD")


def _conid_set(contract) -> bool:
	"""Whether qualifyContracts mutated this contract with a conid."""
	return bool(getattr(contract, "conId", 0))


def _pick_price(ticker) -> float | None:
	"""Pick the most reliable non-NaN price from an ib_async Ticker.

	Handles both live (``last``, ``bid``, ``ask``, ``close``) and delayed-frozen
	(``delayedLast``, ``delayedBid``, …) fields populated by marketDataType=3.
	"""
	def _ok(x):
		return x is not None and not math.isnan(x) and x > 0

	mp = ticker.marketPrice() if hasattr(ticker, "marketPrice") else None
	if _ok(mp):
		return float(mp)
	for field in ("last", "delayedLast", "close", "delayedClose"):
		v = getattr(ticker, field, None)
		if _ok(v):
			return float(v)
	for bid_f, ask_f in (("bid", "ask"), ("delayedBid", "delayedAsk")):
		bid = getattr(ticker, bid_f, None)
		ask = getattr(ticker, ask_f, None)
		if _ok(bid) and _ok(ask):
			return float((bid + ask) / 2)
	return None


def _duration_str(days: int) -> str:
	"""Map a calendar-day window to IBKR's ``durationStr`` grammar."""
	if days <= 7:
		return f"{days} D"
	if days <= 60:
		return f"{max(days, 30)} D"
	if days <= 365:
		months = max(1, days // 30)
		return f"{months} M"
	years = max(1, days // 365)
	return f"{years} Y"
