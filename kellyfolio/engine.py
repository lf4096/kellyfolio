"""Orchestrator: load → simulate → price → optimize → report.

Pipeline:

* Monte Carlo over correlated terminal prices (``core.simulate``).
* Options re-priced at T_rebal via Black-Scholes; IV reverse-solved from
  each position's current market mark (``core.options``, ``core.payoff``).
* Numerical fractional Kelly via SLSQP (``core.optimize``), jointly sizing
  stocks AND options under per-position, gross-leverage and (optionally)
  per-underlying exposure caps.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from kellyfolio.core import correlate, optimize, payoff, simulate
from kellyfolio.core.payoff import OptionInfo
from kellyfolio.data.providers import fetch_spots
from kellyfolio.data.providers.base import Instrument, MarketDataProvider
from kellyfolio.models import (
	AccountSnapshot,
	GlobalConfig,
	OptionPosition,
	Position,
	StockPosition,
	Underlying,
	ViewsFile,
	signed_weight,
)

log = logging.getLogger(__name__)

DEFAULT_FALLBACK_SIGMA = 0.30        # used when no history is available
COND_WARN_THRESHOLD = 100.0          # correlation condition number that triggers a note


class MissingViewError(Exception):
	"""Raised when positions reference underlyings that have no view and the
	``missing_view`` policy is ``error``.

	A plain ``Exception`` (not ``SystemExit``) so callers on every surface can
	handle it uniformly: the CLI turns it into a stderr hint + exit code, and
	the web run worker's ``except Exception`` marks the run failed instead of
	leaving it stuck in ``running`` forever.
	"""

	def __init__(self, missing: set[str]) -> None:
		self.missing = sorted(missing)
		super().__init__("no view for: " + ", ".join(self.missing))


@dataclass
class PositionRow:
	id: str
	kind: str                   # 'stock' | 'option' | 'cash'
	underlying: str
	mode: str                   # 'optimize' | 'hold' | 'passive' | 'skip' | 'cash'
	current_weight: float
	target_weight: float
	value_base: float
	target_value_base: float
	qty: float = float("nan")           # current units (shares / contracts)
	target_qty: float = float("nan")    # target units to hold
	mu: float = float("nan")    # per-path mean return (view-derived)
	sigma: float = float("nan") # per-path stdev (over the rebalance horizon)
	implied_return: float = float("nan")  # return implied by the current weight
	view_vol: float = float("nan")        # underlying annualized vol implied by the view
	implied_vol: float = float("nan")     # option market IV (annualized)
	delta: float = float("nan")


@dataclass
class Allocation:
	as_of: str
	cfg: GlobalConfig
	total_nav: float
	rows: list[PositionRow]
	expected_growth: float                 # E[log(1+r_p)] at the f-Kelly optimum
	gross_leverage_target: float
	port_mean: float
	port_std: float
	port_var_5: float
	port_worst: float
	n_paths: int
	corr_condition: float = 1.0            # condition number of the correlation matrix
	notes: list[str] = field(default_factory=list)


def run(
	account: AccountSnapshot,
	views: ViewsFile,
	provider: MarketDataProvider,
	*,
	n_paths: int = 10_000,
	seed: int | None = 0,
) -> Allocation:
	cfg = views.global_config()
	notes: list[str] = []
	views_by_ticker = {u.ticker: u for u in views.underlyings}

	# Optionally add a flat stock candidate for any viewed underlying with no held
	# stock leg, so the optimizer can size it from zero (held-via-options or not
	# held at all).
	if cfg.synthetic_stock_for_views:
		account = _add_synthetic_stocks(account, views_by_ticker, notes)

	# 1) Spot per underlying (stock mark; for options-only underlyings,
	#    take it from the view if the user supplied current_price).
	spot_by_underlying = _build_spot_map(account, views_by_ticker)

	# 2) Classify each position into a mode based on view presence and policy.
	classified = _classify_positions(account.positions, views_by_ticker, cfg.missing_view)
	_check_missing_view(classified.missing_tickers, cfg.missing_view)

	# 2b) For active positions whose underlying has no spot yet (options-only
	#     underlyings without a stock leg and without a user-supplied
	#     current_price), fetch from the provider.
	missing_spot_tickers = sorted({
		p.underlying for p in (classified.optimize + classified.hold)
		if p.underlying not in spot_by_underlying
	})
	if missing_spot_tickers:
		instruments = _make_instruments(missing_spot_tickers, account, views_by_ticker)
		fetched, fb = fetch_spots(provider, instruments)
		if fb:
			notes.append(f"spot fallback (yfinance) covered: {', '.join(fb)}")
		spot_by_underlying.update(fetched)
		still_missing = [t for t in missing_spot_tickers if t not in fetched]
		if still_missing:
			notes.append(
				"could not fetch spot for: " + ", ".join(still_missing)
				+ " (these underlyings are skipped - set current_price in views.yaml)"
			)
			classified = _drop_underlyings(classified, set(still_missing))

	if classified.missing_tickers:
		notes.append(
			f"no view for: {', '.join(sorted(classified.missing_tickers))} (policy: {cfg.missing_view})"
		)
	if classified.skipped:
		notes.append(
			"skipped positions are excluded from the optimization but still in the report: "
			+ ", ".join(p.id for p in classified.skipped)
		)

	# Active = decision variables (optimize + passive) plus locked (hold).
	# Held positions stay in the returns matrix so leverage accounting is
	# automatic — their weight is pinned via SLSQP bounds.
	active_positions = classified.optimize + classified.hold

	# 3) Historical prices for σ-passive and correlation structure.
	active_underlyings = sorted({p.underlying for p in active_positions})
	prices = _fetch_history(provider, active_underlyings, account, views_by_ticker, cfg)
	sigma_passive = _passive_sigmas(prices, active_underlyings, cfg.trading_days_per_year)
	fallback_sigma_tickers = [
		t for t in active_underlyings
		if t not in (prices.columns if prices is not None else [])
	]
	if fallback_sigma_tickers:
		notes.append(
			"no price history for: " + ", ".join(fallback_sigma_tickers)
			+ f" (using default sigma={DEFAULT_FALLBACK_SIGMA:.0%}; result is approximate)"
		)

	# 4) Build sim specs and the correlation matrix in the same order.
	sim_specs = [
		simulate.SimSpec(
			ticker=t,
			spot=_require_spot(t, spot_by_underlying),
			view=views_by_ticker.get(t),
			sigma_passive_annual=sigma_passive.get(t, DEFAULT_FALLBACK_SIGMA),
		)
		for t in active_underlyings
	]
	corr = correlate.historical_correlation(prices, active_underlyings)
	corr = correlate.apply_overrides(corr, active_underlyings, views.correlation_overrides)
	corr_condition = correlate.condition_number(corr)
	if not np.isfinite(corr_condition) or corr_condition > COND_WARN_THRESHOLD:
		shown = f"{corr_condition:,.0f}" if np.isfinite(corr_condition) else "very high (near-singular)"
		notes.append(
			f"correlation matrix is ill-conditioned (condition number {shown}); "
			f"near-collinear underlyings make the allocation sensitive to "
			f"estimation error — consider correlation_overrides or fewer overlapping names"
		)
	if not active_underlyings:
		notes.append("nothing to optimize: no active positions")

	# 5) Simulate terminal prices for all active underlyings on the same RNG seed.
	terminal_prices = simulate.simulate_terminal_prices(
		sim_specs,
		account.as_of,
		cfg.rebalance_horizon_days,
		corr,
		n_paths=n_paths,
		seed=seed,
		trading_days_per_year=cfg.trading_days_per_year,
		distribution=cfg.effective_distribution(),
		shape_scaling=cfg.view_shape_scaling,
	)

	# 6) Reverse-solve option IVs from their current market marks. Options
	#    whose IV can't be solved (mark outside no-arb bounds, stale data, ...)
	#    are dropped from the active set — leaving them with all-zero returns
	#    would let SLSQP pin them at the position cap on phantom edge.
	option_info = payoff.derive_implied_vols(
		active_positions, spot_by_underlying, account.as_of, cfg.risk_free,
	)
	iv_dropped = [
		p for p in active_positions
		if isinstance(p, OptionPosition) and p.id not in option_info
	]
	if iv_dropped:
		notes.append(
			"could not solve IV for: " + ", ".join(p.id for p in iv_dropped)
			+ " (held at current weight; check mark vs spot — deep-ITM American"
			" puts can legitimately mark above the European no-arbitrage bound)"
		)
		drop_ids = {p.id for p in iv_dropped}
		classified = _Classified(
			optimize=[p for p in classified.optimize if p.id not in drop_ids],
			hold=[p for p in classified.hold if p.id not in drop_ids],
			skipped=classified.skipped + iv_dropped,
			missing_tickers=classified.missing_tickers,
		)
		active_positions = classified.optimize + classified.hold

	# 7) Returns matrix for everything in `active_positions`.
	R = payoff.returns_matrix(
		active_positions,
		terminal_prices,
		option_info,
		account.as_of,
		cfg.rebalance_horizon_days,
		cfg.risk_free,
	)

	# 8) Pin held positions via per-asset bounds; optimize the rest.
	rf_horizon = cfg.risk_free * cfg.rebalance_horizon_days / 365.0
	target_w = optimize.solve(
		R,
		active_positions,
		{p.id for p in classified.hold},
		account.total_nav,
		cfg,
		rf_horizon,
		option_info,
		spot_by_underlying,
	)

	# Skipped positions (no view with skip policy, unsolvable IV, missing spot)
	# stay at their current weight but are invisible to the leverage cap and the
	# portfolio risk stats below — surface the blind spot when it is material.
	skipped_gross = sum(
		abs(signed_weight(p, account.total_nav)) for p in classified.skipped
	)
	if skipped_gross > 0.01:
		notes.append(
			f"skipped positions carry {skipped_gross:.1%} gross exposure that is"
			" not counted against max_leverage or in the portfolio risk stats"
		)

	# Portfolio per-path return including cash earning r_f over the window.
	def _port_returns(w: np.ndarray) -> np.ndarray:
		if R.size == 0 or w.size == 0:
			return np.zeros(n_paths)
		return R @ w + (1.0 - float(np.sum(np.abs(w)))) * rf_horizon

	port = _port_returns(target_w)
	stats = {
		"mean": float(np.mean(port)) if port.size else 0.0,
		"std": float(np.std(port)) if port.size else 0.0,
		"var_5": float(np.quantile(port, 0.05)) if port.size else 0.0,
		"worst": float(np.min(port)) if port.size else 0.0,
	}
	# Diagnostic: how many MC paths produced "bankruptcy" (1+r < clamp floor)
	# at the chosen weights? Non-zero means the displayed growth is optimistic.
	clamped = int(np.sum(1.0 + port < optimize.LOG_FLOOR)) if port.size else 0
	if clamped > 0:
		notes.append(
			f"warning: {clamped}/{len(port)} simulated paths show portfolio "
			f"return <= -100% at target weights; reported growth is clamped"
		)
	post_growth = (
		float(np.mean(np.log(np.maximum(1.0 + port, optimize.LOG_FLOOR))))
		if port.size else 0.0
	)
	gross_target = float(np.sum(np.abs(target_w))) if target_w.size else 0.0

	# Black-Litterman reverse optimization: the return implied by each position's
	# current weight, for comparison against its view-derived mean.
	implied = _implied_returns(R, active_positions, account.total_nav, cfg, rf_horizon)

	# Annualized view-implied vol per underlying — directly comparable to option IV.
	view_vols = _view_vols_annual(views_by_ticker, spot_by_underlying, account.as_of)

	# 9) Build rows.
	rows = _build_rows(
		account, classified, active_positions, target_w, R, option_info, implied, view_vols,
	)

	return Allocation(
		as_of=account.as_of.isoformat(),
		cfg=cfg,
		total_nav=account.total_nav,
		rows=rows,
		expected_growth=post_growth,
		gross_leverage_target=gross_target,
		port_mean=stats["mean"],
		port_std=stats["std"],
		port_var_5=stats["var_5"],
		port_worst=stats["worst"],
		n_paths=n_paths,
		corr_condition=corr_condition,
		notes=notes,
	)


def _add_synthetic_stocks(
	account: AccountSnapshot,
	views_by_ticker: dict[str, Underlying],
	notes: list[str],
) -> AccountSnapshot:
	"""Append a zero-position stock for every viewed underlying with no held stock
	leg, so the optimizer can size it from flat.

	Covers both names held only via options (the stock is a cleaner vehicle than
	the option) and names not held at all (a watchlist view → buy candidate).
	Needs ``view.current_price`` for the spot. Fx is taken from a held position in
	the same currency so the displayed target share count is right for non-USD
	names (weights/returns are fx-invariant either way).
	"""
	held_stocks = {p.underlying for p in account.positions if isinstance(p, StockPosition)}
	ccy_fx = {p.currency: p.fx_to_base for p in account.positions}
	added: list[StockPosition] = []
	for t in sorted(set(views_by_ticker) - held_stocks):
		view = views_by_ticker[t]
		if not view.current_price:
			continue
		currency = view.currency or "USD"
		added.append(StockPosition(
			id=f"{t.lower()}_stock",
			underlying=t,
			exchange=view.exchange or "",
			currency=currency,
			fx_to_base=ccy_fx.get(currency, 1.0),
			qty=0.0,
			current_price=view.current_price,
			cost_basis=view.current_price,
			side="Long",
			value_local=0.0,
			value_base=0.0,
		))
	if not added:
		return account
	notes.append(
		"synthetic stock (flat start) added for: "
		+ ", ".join(p.underlying for p in added)
	)
	return account.model_copy(update={"positions": list(account.positions) + added})


# --- classification ---------------------------------------------------------


@dataclass
class _Classified:
	optimize: list[Position] = field(default_factory=list)
	hold: list[Position] = field(default_factory=list)
	skipped: list[Position] = field(default_factory=list)
	missing_tickers: set[str] = field(default_factory=set)


def _classify_positions(
	positions: list[Position],
	views_by_ticker: dict[str, Underlying],
	policy: str,
) -> _Classified:
	# `passive` lands in `optimize` because the optimizer can still resize it
	# (just with μ=0 and σ from history). `hold` lands in its own bucket so
	# it gets pinned via bounds in the solve. `error` is caught earlier so the
	# missing-view tickers below are never reached under that policy.
	bucket = {"hold": "hold", "passive": "optimize", "skip": "skipped"}
	out = _Classified()
	for p in positions:
		if p.underlying in views_by_ticker:
			out.optimize.append(p)
			continue
		out.missing_tickers.add(p.underlying)
		target = bucket.get(policy)
		if target == "hold":
			out.hold.append(p)
		elif target == "skipped":
			out.skipped.append(p)
		elif target == "optimize":
			out.optimize.append(p)
	return out


def _drop_underlyings(c: "_Classified", drop: set[str]) -> "_Classified":
	"""Move positions on `drop` underlyings out of optimize/hold and into skipped."""
	return _Classified(
		optimize=[p for p in c.optimize if p.underlying not in drop],
		hold=[p for p in c.hold if p.underlying not in drop],
		skipped=c.skipped + [p for p in (c.optimize + c.hold) if p.underlying in drop],
		missing_tickers=c.missing_tickers,
	)


def _check_missing_view(missing: set[str], policy: str) -> None:
	if missing and policy == "error":
		raise MissingViewError(missing)


# --- spot / history / sigma -------------------------------------------------


def _build_spot_map(
	account: AccountSnapshot,
	views_by_ticker: dict[str, Underlying],
) -> dict[str, float]:
	# Only positive marks count: a halted/delisted stock with a 0 mark falls
	# through to the provider spot fetch instead of poisoning log(price/spot).
	out: dict[str, float] = {}
	for p in account.positions:
		if isinstance(p, StockPosition) and p.current_price > 0:
			out[p.underlying] = p.current_price
	for ticker, view in views_by_ticker.items():
		if ticker not in out and view.current_price and view.current_price > 0:
			out[ticker] = view.current_price
	return out


def _require_spot(ticker: str, spot_by_underlying: dict[str, float]) -> float:
	spot = spot_by_underlying.get(ticker)
	if spot is not None and spot > 0:
		return spot
	raise ValueError(
		f"{ticker}: no positive spot price (only option positions with no "
		f"current_price in views.yaml, or a zero/negative broker mark)"
	)


def _fetch_history(
	provider: MarketDataProvider,
	tickers: list[str],
	account: AccountSnapshot,
	views_by_ticker: dict[str, Underlying],
	cfg: GlobalConfig,
) -> pd.DataFrame:
	if not tickers:
		return pd.DataFrame()
	return provider.history(
		_make_instruments(tickers, account, views_by_ticker), cfg.history_days,
	)


def _make_instruments(
	tickers: list[str],
	account: AccountSnapshot,
	views_by_ticker: dict[str, Underlying],
) -> list[Instrument]:
	"""Build ``Instrument`` triples for ``tickers``, drawing exchange/currency
	from either an existing stock position or the user's view (if any)."""
	stocks = {p.underlying: p for p in account.positions if isinstance(p, StockPosition)}
	return [
		Instrument(
			ticker=t,
			exchange=_exchange_for(t, stocks, views_by_ticker),
			currency=_currency_for(t, stocks, views_by_ticker),
		)
		for t in tickers
	]


def _passive_sigmas(prices, tickers: list[str], trading_days_per_year: int) -> dict[str, float]:
	if prices is None or len(prices.columns) == 0:
		return {t: DEFAULT_FALLBACK_SIGMA for t in tickers}
	out: dict[str, float] = {}
	for t in tickers:
		if t not in prices.columns:
			out[t] = DEFAULT_FALLBACK_SIGMA
			continue
		log_rets = np.log(prices[t]).diff().dropna()
		if len(log_rets) < 5:
			out[t] = DEFAULT_FALLBACK_SIGMA
		else:
			out[t] = float(log_rets.std() * math.sqrt(trading_days_per_year))
	return out


def _exchange_for(ticker, stocks, views):
	if ticker in stocks:
		return stocks[ticker].exchange
	v = views.get(ticker)
	return v.exchange if (v and v.exchange) else ""


def _currency_for(ticker, stocks, views):
	if ticker in stocks:
		return stocks[ticker].currency
	v = views.get(ticker)
	return v.currency if (v and v.currency) else "USD"


# --- row assembly -----------------------------------------------------------


def _unit_value_base(p: Position) -> float:
	"""Base-currency value of one unit (share / contract). Works for flat
	positions (qty 0) where value_base/qty would be undefined."""
	mult = p.multiplier if isinstance(p, OptionPosition) else 1.0
	return p.current_price * mult * p.fx_to_base


def _view_vols_annual(
	views_by_ticker: dict[str, Underlying],
	spot_by_underlying: dict[str, float],
	as_of: date,
) -> dict[str, float]:
	"""Annualized volatility implied by each continuous view's scenarios.

	Same units as an option's market IV (annualized, underlying-level), so the
	two can be compared directly: IV above the view vol means the option
	prices in more volatility than the view expects (i.e. it is "expensive vol").
	"""
	out: dict[str, float] = {}
	for t, view in views_by_ticker.items():
		if view.view_type != "continuous" or not view.scenarios or not view.view_horizon:
			continue
		spot = spot_by_underlying.get(t)
		if not spot or spot <= 0:
			continue
		days = (view.view_horizon - as_of).days
		if days <= 0:
			continue
		lrs = [(s.p, math.log(s.price / spot)) for s in view.scenarios]
		mu = sum(p * r for p, r in lrs)
		var = sum(p * (r - mu) ** 2 for p, r in lrs)
		out[t] = math.sqrt(var) * math.sqrt(365.0 / days)
	return out


def _implied_returns(
	R: np.ndarray,
	active_positions: list[Position],
	nav: float,
	cfg: GlobalConfig,
	rf_horizon: float,
) -> np.ndarray:
	"""Return the horizon expected return implied by each position's *current*
	weight (Black-Litterman reverse optimization).

	From the fractional-Kelly first-order condition ``w = f · Σ⁻¹ (m − r_f)``,
	invert to ``m_implied = r_f + (1/f) · Σ w_current``. Comparing this against
	the view-derived mean ``μ`` (per row) flags over-/under-betting: an implied
	return above the view means the current weight bets more than the view
	justifies; below means there is room to add.
	"""
	n = R.shape[1] if R.ndim == 2 and R.size else 0
	if n == 0:
		return np.zeros(0)
	w_cur = np.array([signed_weight(p, nav) for p in active_positions])
	cov = np.atleast_2d(np.cov(R, rowvar=False))
	return rf_horizon + (cov @ w_cur) / cfg.kelly_fraction


def _build_rows(
	account: AccountSnapshot,
	classified: _Classified,
	active_positions: list[Position],
	target_w: np.ndarray,
	R: np.ndarray,
	option_info: dict[str, OptionInfo],
	implied: np.ndarray,
	view_vols: dict[str, float],
) -> list[PositionRow]:
	rows: list[PositionRow] = []
	hold_ids = {p.id for p in classified.hold}
	for j, p in enumerate(active_positions):
		cw = signed_weight(p, account.total_nav)
		tw = float(target_w[j])
		col = R[:, j] if R.size else np.zeros(0)
		mu = float(np.mean(col)) if col.size else float("nan")
		sig = float(np.std(col)) if col.size else float("nan")
		info = option_info.get(p.id)
		mode = "hold" if p.id in hold_ids else "optimize"
		unit_val = _unit_value_base(p)
		rows.append(PositionRow(
			id=p.id,
			kind="option" if isinstance(p, OptionPosition) else "stock",
			underlying=p.underlying,
			mode=mode,
			current_weight=cw,
			target_weight=tw,
			value_base=p.value_base,
			target_value_base=tw * account.total_nav,
			qty=p.qty,
			target_qty=(tw * account.total_nav) / unit_val if unit_val else float("nan"),
			mu=mu,
			sigma=sig,
			implied_return=float(implied[j]) if implied.size else float("nan"),
			view_vol=view_vols.get(p.underlying, float("nan")),
			implied_vol=info.implied_vol if info else float("nan"),
			delta=info.delta if info else float("nan"),
		))
	for p in classified.skipped:
		cw = signed_weight(p, account.total_nav)
		rows.append(PositionRow(
			id=p.id,
			kind="option" if isinstance(p, OptionPosition) else "stock",
			underlying=p.underlying,
			mode="skip",
			current_weight=cw,
			target_weight=cw,
			value_base=p.value_base,
			target_value_base=p.value_base,
			qty=p.qty,
			target_qty=p.qty,
			view_vol=view_vols.get(p.underlying, float("nan")),
		))
	# Cash residual.
	cash_w_now = account.cash_base / account.total_nav
	cash_w_target = 1.0 - sum(r.target_weight for r in rows)
	rows.append(PositionRow(
		id="cash",
		kind="cash",
		underlying="CASH",
		mode="cash",
		current_weight=cash_w_now,
		target_weight=cash_w_target,
		value_base=account.cash_base,
		target_value_base=cash_w_target * account.total_nav,
		mu=0.0,
		sigma=0.0,
	))
	return rows
