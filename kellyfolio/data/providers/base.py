"""Abstract market-data interface."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import pandas as pd


@dataclass(frozen=True)
class Instrument:
	"""A tradeable identified by (ticker, exchange, currency).

	Backends translate this to their native symbol form internally
	(yfinance suffixes, IBKR contract resolution, etc.).
	"""

	ticker: str
	exchange: str
	currency: str = "USD"


class MarketDataProvider(Protocol):
	"""Minimal surface the engine needs: daily history and spot quotes."""

	def history(self, instruments: list[Instrument], days: int) -> pd.DataFrame:
		"""Return daily close prices for ``instruments`` over the last ``days``
		calendar days.

		Returns a DataFrame indexed by date with one column per instrument,
		labeled by ``Instrument.ticker``. Missing data is left as NaN.
		"""
		...

	def spot(self, instruments: list[Instrument]) -> dict[str, float]:
		"""Return the latest available price for each instrument.

		Returns a ``{ticker: price}`` map. Tickers for which the provider
		can't deliver a price are omitted (callers must handle absences).
		"""
		...
