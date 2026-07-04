"""Shared pytest fixtures.

Keeps test files compact by centralising the synthetic position / view /
account objects most tests need. Each builder returns a *fresh* object so
mutations in one test don't bleed into another.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from kellyfolio.data.providers.base import Instrument
from kellyfolio.models import (
	AccountSnapshot,
	OptionPosition,
	Scenario,
	StockPosition,
	Underlying,
	ViewsFile,
)


TODAY = date(2026, 6, 4)
ONE_YEAR_OUT = TODAY + timedelta(days=365)
TWO_YEARS_OUT = TODAY + timedelta(days=730)


# --- position builders ------------------------------------------------------


def make_stock(
	ticker: str = "GOOG",
	qty: float = 100,
	current_price: float = 100.0,
	side: str = "Long",
	exchange: str = "NASDAQ",
	currency: str = "USD",
	fx: float = 1.0,
) -> StockPosition:
	value_local = abs(qty * current_price)
	return StockPosition(
		id=f"{ticker.lower()}_{exchange.lower()}",
		underlying=ticker,
		exchange=exchange,
		currency=currency,
		fx_to_base=fx,
		qty=qty,
		current_price=current_price,
		cost_basis=current_price,
		side=side,
		value_local=value_local,
		value_base=value_local * fx,
	)


def make_option(
	underlying: str = "NVDA",
	strike: float = 100.0,
	expiration: date = TWO_YEARS_OUT,
	option_type: str = "C",
	qty: float = 1,
	current_price: float = 10.0,
	multiplier: float = 100.0,
	side: str = "Long",
) -> OptionPosition:
	value_local = qty * current_price * multiplier
	return OptionPosition(
		id=f"{underlying.lower()}_{expiration.strftime('%Y%m%d')}{option_type.lower()}{int(strike)}",
		underlying=underlying,
		exchange="CBOE",
		currency="USD",
		fx_to_base=1.0,
		option_type=option_type,
		strike=strike,
		expiration=expiration,
		multiplier=multiplier,
		qty=qty,
		current_price=current_price,
		cost_basis=current_price,
		side=side,
		value_local=value_local,
		value_base=value_local,
	)


# --- view builders ----------------------------------------------------------


def make_continuous_view(
	ticker: str = "GOOG",
	spot_anchor: float = 100.0,
	bull_pct: float = 0.30,
	tail_pct: float = -0.20,
	view_horizon: date = ONE_YEAR_OUT,
) -> Underlying:
	"""Default: bullish view with mild positive drift; useful as the 'has edge' case."""
	return Underlying(
		ticker=ticker,
		view_type="continuous",
		view_horizon=view_horizon,
		scenarios=[
			Scenario(name="bull", p=0.40, price=spot_anchor * (1 + bull_pct)),
			Scenario(name="base", p=0.40, price=spot_anchor * 1.05),
			Scenario(name="bear", p=0.20, price=spot_anchor * (1 + tail_pct)),
		],
	)


# --- account + views builders -----------------------------------------------


def make_account(
	positions: list | None = None,
	*,
	total_nav: float = 100_000.0,
	cash_base: float = 10_000.0,
	as_of: date = TODAY,
) -> AccountSnapshot:
	return AccountSnapshot(
		as_of=as_of,
		base_currency="USD",
		total_nav=total_nav,
		cash_base=cash_base,
		positions=positions or [],
	)


def make_views(
	underlyings: list[Underlying] | None = None,
	*,
	kelly_fraction: float = 0.4,
	max_position_weight: float = 0.25,
	max_leverage: float = 1.5,
	missing_view: str = "skip",
	rebalance_horizon_days: int = 60,
	risk_free: float = 0.045,
	short_allowed: bool = False,
) -> ViewsFile:
	return ViewsFile(
		kelly_fraction=kelly_fraction,
		max_position_weight=max_position_weight,
		max_leverage=max_leverage,
		missing_view=missing_view,
		rebalance_horizon_days=rebalance_horizon_days,
		risk_free=risk_free,
		short_allowed=short_allowed,
		underlyings=underlyings or [],
	)


# --- stub provider ----------------------------------------------------------


class StubProvider:
	"""In-memory ``MarketDataProvider`` for engine tests.

	Holds canned history and spot maps so tests stay deterministic and
	independent of real markets.
	"""

	def __init__(
		self,
		history: pd.DataFrame | None = None,
		spots: dict[str, float] | None = None,
	) -> None:
		self._history = history if history is not None else pd.DataFrame()
		self._spots = spots or {}

	def history(self, instruments: list[Instrument], days: int) -> pd.DataFrame:
		cols = [i.ticker for i in instruments if i.ticker in self._history.columns]
		return self._history[cols] if cols else pd.DataFrame()

	def spot(self, instruments: list[Instrument]) -> dict[str, float]:
		return {i.ticker: self._spots[i.ticker] for i in instruments if i.ticker in self._spots}


@pytest.fixture
def stub_provider():
	"""Default empty provider; tests pass ``history``/``spots`` to override."""
	return StubProvider()


def make_history_with_drift(
	tickers: list[str],
	days: int = 180,
	daily_drift: float = 0.001,
	daily_sigma: float = 0.01,
	*,
	seed: int = 7,
) -> pd.DataFrame:
	"""Synthesise a price DataFrame with controlled drift for cap-binding tests."""
	rng = np.random.default_rng(seed)
	dates = pd.date_range("2025-12-01", periods=days, freq="B")
	cols = {}
	for t in tickers:
		log_rets = rng.normal(daily_drift, daily_sigma, size=days)
		cols[t] = 100 * np.exp(np.cumsum(log_rets))
	return pd.DataFrame(cols, index=dates)
