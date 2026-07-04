"""Convert simulated terminal prices into per-position return distributions.

Returns are *unsigned, per-unit*: r_i = V_T / V_0 - 1. The optimizer applies
the sign via the weight (long → positive w, short → negative w), so ``side``
is never baked into r here.

Options price assumption: re-priced at T_rebal via Black-Scholes with the
position's *current* implied vol (reverse-solved from its market mark) held
constant — that is, vol-of-vol is assumed zero. FX risk over the rebalance
window is likewise ignored.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import date

import numpy as np

from kellyfolio.core import options
from kellyfolio.models import OptionPosition, Position, StockPosition

log = logging.getLogger(__name__)


@dataclass
class OptionInfo:
	"""Computed metadata for one option position."""

	implied_vol: float       # reverse-solved from current market mark
	delta: float
	gamma: float
	vega: float


def derive_implied_vols(
	positions: list[Position],
	spot_by_underlying: dict[str, float],
	as_of: date,
	risk_free: float,
) -> dict[str, OptionInfo]:
	"""For each option position, reverse-solve IV and pre-compute Greeks at t=now."""
	out: dict[str, OptionInfo] = {}
	for p in positions:
		if not isinstance(p, OptionPosition):
			continue
		spot = spot_by_underlying.get(p.underlying)
		if spot is None or p.current_price <= 0:
			continue
		t_yrs = max((p.expiration - as_of).days / 365.0, 0.0)
		if t_yrs <= 0:
			continue
		iv = options.implied_vol(
			p.current_price, spot, p.strike, t_yrs, risk_free, p.option_type
		)
		if math.isnan(iv):
			log.warning(
				"could not solve IV for %s (mark=%.4f, spot=%.2f); skipping — "
				"deep-ITM American puts can mark above the European bound "
				"(early-exercise premium)",
				p.id, p.current_price, spot,
			)
			continue
		g = options.bs_greeks(spot, p.strike, t_yrs, iv, risk_free, p.option_type)
		out[p.id] = OptionInfo(implied_vol=iv, delta=g.delta, gamma=g.gamma, vega=g.vega)
	return out


def returns_matrix(
	positions: list[Position],
	terminal_prices: dict[str, np.ndarray],
	option_info: dict[str, OptionInfo],
	as_of: date,
	horizon_days: int,
	risk_free: float,
) -> np.ndarray:
	"""Return (n_paths, len(positions)) per-position return matrix.

	Per-path returns are simple returns r = V_T/V_0 - 1, NOT log returns,
	because the optimizer maximizes E[log(1 + w·r)] over paths and that
	formulation expects simple returns inside the log argument.
	"""
	if not terminal_prices or not positions:
		return np.zeros((0, len(positions)))

	n_paths = next(iter(terminal_prices.values())).size
	horizon_yrs = horizon_days / 365.0
	R = np.zeros((n_paths, len(positions)))

	for j, p in enumerate(positions):
		S_T = terminal_prices.get(p.underlying)
		if S_T is None:
			continue
		if isinstance(p, StockPosition):
			if p.current_price <= 0:
				continue
			R[:, j] = S_T / p.current_price - 1.0
		elif isinstance(p, OptionPosition):
			if p.current_price <= 0:
				continue
			info = option_info.get(p.id)
			if info is None:
				continue
			t_remaining = max((p.expiration - as_of).days / 365.0 - horizon_yrs, 0.0)
			V_T = options.bs_price(
				S_T, p.strike, t_remaining, info.implied_vol, risk_free, p.option_type
			)
			R[:, j] = V_T / p.current_price - 1.0
	return R
