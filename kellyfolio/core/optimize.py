"""Numerical fractional-Kelly optimizer.

Maximizes the expected log growth E[ln(1 + w·r)] over Monte Carlo paths via
SLSQP, with three independent, *hard and reachable* ceilings on the final
weights:

* ``max_position_weight`` — cap on each |wᵢ|; not scaled by the Kelly
  fraction, so a high-conviction name may use the full cap.
* ``max_leverage``        — cap on the gross Σ|wᵢ|.
* ``max_underlying_exposure`` (optional) — cap on each underlying's
  delta-adjusted exposure summed across all its legs. ``max_position_weight``
  bounds an option leg only by premium weight, which is a weak proxy for its
  true notional risk; this cap closes that gap.

``kelly_fraction`` (f) scales how aggressively the solve bets toward those
ceilings: full Kelly is solved in a box inflated by 1/f and the optimizable
weights are then haircut by f, so interior bets land at the classic f·w*
while saturated bets sit exactly on the hard caps. Held positions are pinned
at their current weight and never rescaled. The 1 − Σ|w| cash residual earns
the risk-free rate inside the objective, so the solve optimizes true growth.
"""

from __future__ import annotations

import logging
import math

import numpy as np
from scipy.optimize import minimize

from kellyfolio.core.payoff import OptionInfo
from kellyfolio.models import (
	GlobalConfig,
	OptionPosition,
	Position,
	signed_weight,
)

log = logging.getLogger(__name__)

# Portfolio returns below LOG_FLOOR − 1 are treated as (near-)ruin.
LOG_FLOOR = 1e-6
_LOG_FLOOR_LOG = math.log(LOG_FLOOR)


def growth_log(x: np.ndarray) -> np.ndarray:
	"""log(x), linearly extended below ``LOG_FLOOR``: log(ε) + (x−ε)/ε for x < ε.

	Keeps the Kelly objective finite on bankruptcy paths while agreeing with
	the analytic gradient 1/max(x, ε) everywhere. A hard clamp would be flat
	below the floor and disagree with that gradient, stalling SLSQP's line
	search exactly where the optimizer must be pushed away from ruin.
	"""
	return np.where(
		x >= LOG_FLOOR,
		np.log(np.maximum(x, LOG_FLOOR)),
		_LOG_FLOOR_LOG + (x - LOG_FLOOR) / LOG_FLOOR,
	)


def neg_growth(w: np.ndarray, R: np.ndarray, rf_horizon: float) -> float:
	"""−E[log(1 + w·r)] with the 1 − Σ|w| cash residual earning rf_horizon."""
	port = R @ w + (1.0 - float(np.sum(np.abs(w)))) * rf_horizon
	return -float(np.mean(growth_log(1.0 + port)))


def neg_growth_grad(w: np.ndarray, R: np.ndarray, rf_horizon: float) -> np.ndarray:
	port = R @ w + (1.0 - float(np.sum(np.abs(w)))) * rf_horizon
	denom = np.maximum(1.0 + port, LOG_FLOOR)
	# d/dw_i: derivative of R@w is R[:, i]; derivative of -|w_i|·rf is -sign(w_i)·rf.
	# 1/denom is the exact derivative of growth_log on both branches.
	sign_w = np.sign(w)
	return -np.mean((R - sign_w[None, :] * rf_horizon) / denom[:, None], axis=0)


def solve(
	R: np.ndarray,
	active_positions: list[Position],
	hold_ids: set[str],
	total_nav: float,
	cfg: GlobalConfig,
	rf_horizon: float,
	option_info: dict[str, OptionInfo],
	spot_by_underlying: dict[str, float],
) -> np.ndarray:
	"""Return target weights for ``active_positions`` (same order as R columns).

	``R`` is the (n_paths, n_positions) per-unit simple-return matrix. Positions
	whose id is in ``hold_ids`` are pinned at their current weight via equality
	bounds; the rest are free within the caps described in the module docstring.
	"""
	n = R.shape[1] if R.ndim == 2 and R.size else 0
	if n == 0:
		return np.zeros(0)

	f = cfg.kelly_fraction

	# Optimizable bets are solved in a box inflated by 1/f so the post-haircut
	# weights can reach the hard caps; held positions are pinned and excluded
	# from the haircut.
	opt_pos_bound = cfg.max_position_weight / f
	w_init = np.zeros(n)
	bounds: list[tuple[float, float]] = []
	held_gross = 0.0
	for j, p in enumerate(active_positions):
		cw = signed_weight(p, total_nav)
		if p.id in hold_ids:
			bounds.append((cw, cw))
			w_init[j] = cw
			held_gross += abs(cw)
		else:
			upper = opt_pos_bound
			lower = -opt_pos_bound if cfg.short_allowed else 0.0
			bounds.append((lower, upper))
			w_init[j] = max(min(cw, upper), lower)

	# Gross room for optimizable bets, inflated by 1/f so the final gross can
	# reach max_leverage. Held positions are never force-liquidated.
	opt_gross_room = max(0.0, (cfg.max_leverage - held_gross) / f)
	gross_cap = held_gross + opt_gross_room

	# If the held book already meets/exceeds the leverage cap there is no budget
	# for new bets; seed optimizable legs flat so SLSQP starts feasible (a nonzero
	# current weight would otherwise push Σ|w_init| past gross_cap).
	if opt_gross_room <= 0.0:
		for j, p in enumerate(active_positions):
			if p.id not in hold_ids:
				w_init[j] = 0.0

	constraints: list[dict] = [{
		"type": "ineq",
		"fun": lambda w: gross_cap - float(np.sum(np.abs(w))),
	}]
	if cfg.max_underlying_exposure is not None:
		constraints += _underlying_exposure_constraints(
			active_positions, hold_ids, w_init, f, cfg.max_underlying_exposure,
			option_info, spot_by_underlying,
		)

	result = minimize(
		neg_growth,
		w_init,
		args=(R, rf_horizon),
		jac=neg_growth_grad,
		bounds=bounds,
		constraints=constraints,
		method="SLSQP",
		options={"ftol": 1e-8, "maxiter": 300},
	)
	if not result.success:
		log.warning("SLSQP did not converge cleanly: %s", result.message)

	# Fractional-Kelly haircut: scale optimizable bets toward cash; held pinned.
	w = np.asarray(result.x, dtype=float).copy()
	if f != 1.0:
		for j, p in enumerate(active_positions):
			if p.id not in hold_ids:
				w[j] *= f
	return w


def _underlying_exposure_constraints(
	active_positions: list[Position],
	hold_ids: set[str],
	w_init: np.ndarray,
	f: float,
	cap: float,
	option_info: dict[str, OptionInfo],
	spot_by_underlying: dict[str, float],
) -> list[dict]:
	"""Linear SLSQP constraints capping each underlying's |delta-adjusted
	exposure| at ``cap`` (NAV fraction) on the FINAL weights.

	Exposure per unit of weight: 1 for a stock leg; Δ·S/price for an option leg
	(premium weight × Δ·S/price = delta-adjusted notional / NAV). Optimizable
	solve-space weights are haircut by ``f`` afterwards, so their coefficient
	carries ``f``; held legs are pinned at their current weight. A held book
	already beyond the cap relaxes that underlying's cap to its held exposure —
	held positions are never force-liquidated.
	"""
	n = len(active_positions)
	coef_final = np.zeros(n)          # exposure per unit of FINAL weight
	for j, p in enumerate(active_positions):
		if isinstance(p, OptionPosition):
			info = option_info.get(p.id)
			spot = spot_by_underlying.get(p.underlying)
			if info is None or not spot or p.current_price <= 0:
				continue
			coef_final[j] = info.delta * spot / p.current_price
		else:
			coef_final[j] = 1.0

	constraints: list[dict] = []
	for u in sorted({p.underlying for p in active_positions}):
		a = np.zeros(n)
		held_exp = 0.0
		for j, p in enumerate(active_positions):
			if p.underlying != u:
				continue
			if p.id in hold_ids:
				a[j] = coef_final[j]
				held_exp += coef_final[j] * w_init[j]
			else:
				a[j] = f * coef_final[j]
		cap_u = max(cap, abs(held_exp))
		# |a·w| ≤ cap_u as two smooth linear inequalities.
		constraints.append({
			"type": "ineq",
			"fun": lambda w, a=a, c=cap_u: c - float(a @ w),
			"jac": lambda w, a=a: -a,
		})
		constraints.append({
			"type": "ineq",
			"fun": lambda w, a=a, c=cap_u: c + float(a @ w),
			"jac": lambda w, a=a: a,
		})
	return constraints
