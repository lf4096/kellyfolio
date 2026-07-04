"""yfinance-backed market data provider.

Fetches daily close prices for correlation estimation and spot quotes as the
no-dependencies fallback. Symbol mapping handles US/HK/SG listings; other
exchanges fall through to the raw ticker.
"""

from __future__ import annotations

import logging

import pandas as pd
import yfinance as yf

from kellyfolio.data.providers.base import Instrument

log = logging.getLogger(__name__)


def to_yf_symbol(inst: Instrument) -> str:
	"""Map a (ticker, exchange) pair to a yfinance symbol."""
	exch = (inst.exchange or "").upper()
	t = inst.ticker.strip()
	if exch == "SEHK":
		try:
			return f"{int(t):04d}.HK"
		except ValueError:
			return f"{t}.HK"
	if exch == "SGX":
		return f"{t}.SI"
	# Share-class tickers: brokers write 'BRK B' or 'BRK.B', yfinance wants 'BRK-B'.
	return t.replace(".", "-").replace(" ", "-")


class YFinanceProvider:
	"""Fetch daily close prices and spot quotes via yfinance."""

	def history(self, instruments: list[Instrument], days: int) -> pd.DataFrame:
		if not instruments:
			return pd.DataFrame()

		sym_to_ticker: dict[str, str] = {}
		yf_syms: list[str] = []
		for inst in instruments:
			sym = to_yf_symbol(inst)
			sym_to_ticker[sym] = inst.ticker
			yf_syms.append(sym)

		period = _period_string(days)
		raw = yf.download(
			tickers=" ".join(yf_syms),
			period=period,
			interval="1d",
			auto_adjust=True,
			progress=False,
			group_by="ticker",
			threads=False,
		)

		closes = pd.DataFrame()
		for sym in yf_syms:
			closes[sym_to_ticker[sym]] = _extract_close(raw, sym)

		closes = closes.dropna(axis=1, how="all")
		missing = [
			sym_to_ticker[s] for s in yf_syms if sym_to_ticker[s] not in closes.columns
		]
		if missing:
			log.warning("yfinance returned no data for: %s", ", ".join(missing))
		return closes

	def spot(self, instruments: list[Instrument]) -> dict[str, float]:
		out: dict[str, float] = {}
		for inst in instruments:
			sym = to_yf_symbol(inst)
			try:
				info = yf.Ticker(sym).fast_info
				price = float(info.last_price)
			except Exception as exc:
				log.warning("yfinance spot failed for %s: %s", inst.ticker, exc)
				continue
			if price > 0 and price == price:           # filters NaN
				out[inst.ticker] = price
		return out


def _extract_close(raw: pd.DataFrame, sym: str) -> pd.Series:
	if isinstance(raw.columns, pd.MultiIndex):
		try:
			return raw[sym]["Close"]
		except KeyError:
			return pd.Series(dtype=float)
	return raw.get("Close", pd.Series(dtype=float))


def _period_string(days: int) -> str:
	if days <= 30:
		return "1mo"
	if days <= 90:
		return "3mo"
	if days <= 180:
		return "6mo"
	if days <= 365:
		return "1y"
	return "2y"
