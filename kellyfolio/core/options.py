"""Black-Scholes pricing for European options.

Vectorized over the underlying price so a full Monte Carlo path bundle can be
re-priced in one call. No dividend yield.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import brentq
from scipy.stats import norm


@dataclass(frozen=True)
class Greeks:
	delta: float
	gamma: float
	vega: float       # per +1 vol point (i.e. dV/dσ, σ in decimal)
	theta: float      # per calendar year
	rho: float        # per +1 rate point (rate in decimal)


def bs_price(
	spot: np.ndarray | float,
	strike: float,
	t: float,
	sigma: float,
	r: float,
	option_type: str,
) -> np.ndarray:
	"""Black-Scholes price. ``spot`` may be scalar or array."""
	S = np.asarray(spot, dtype=float)
	if t <= 0 or sigma <= 0:
		intrinsic = np.maximum(S - strike, 0.0) if option_type == "C" else np.maximum(strike - S, 0.0)
		return intrinsic

	d1 = (np.log(S / strike) + (r + 0.5 * sigma * sigma) * t) / (sigma * np.sqrt(t))
	d2 = d1 - sigma * np.sqrt(t)
	disc_k = strike * np.exp(-r * t)
	if option_type == "C":
		return S * norm.cdf(d1) - disc_k * norm.cdf(d2)
	return disc_k * norm.cdf(-d2) - S * norm.cdf(-d1)


def bs_greeks(
	spot: float,
	strike: float,
	t: float,
	sigma: float,
	r: float,
	option_type: str,
) -> Greeks:
	"""Greeks at a single (spot, sigma) point."""
	if t <= 0 or sigma <= 0:
		# Degenerate; return zeros except delta (1 or 0 by moneyness).
		intrinsic_delta = 1.0 if (option_type == "C" and spot > strike) else (
			-1.0 if (option_type == "P" and spot < strike) else 0.0
		)
		return Greeks(delta=intrinsic_delta, gamma=0.0, vega=0.0, theta=0.0, rho=0.0)

	sqrt_t = np.sqrt(t)
	d1 = (np.log(spot / strike) + (r + 0.5 * sigma * sigma) * t) / (sigma * sqrt_t)
	d2 = d1 - sigma * sqrt_t
	pdf_d1 = float(norm.pdf(d1))
	disc_k = strike * np.exp(-r * t)

	if option_type == "C":
		delta = float(norm.cdf(d1))
		theta = (
			-spot * pdf_d1 * sigma / (2.0 * sqrt_t) - r * disc_k * float(norm.cdf(d2))
		)
		rho = t * disc_k * float(norm.cdf(d2))
	else:
		delta = float(norm.cdf(d1)) - 1.0
		theta = (
			-spot * pdf_d1 * sigma / (2.0 * sqrt_t) + r * disc_k * float(norm.cdf(-d2))
		)
		rho = -t * disc_k * float(norm.cdf(-d2))

	gamma = pdf_d1 / (spot * sigma * sqrt_t)
	vega = spot * pdf_d1 * sqrt_t
	return Greeks(delta=delta, gamma=gamma, vega=vega, theta=theta, rho=rho)


def implied_vol(
	market_price: float,
	spot: float,
	strike: float,
	t: float,
	r: float,
	option_type: str,
) -> float:
	"""Reverse-solve σ from an option's market price via Brent's method.

	Returns NaN if the market price is outside no-arbitrage bounds or the
	solver can't bracket a root in [1e-4, 5.0]. Note the bounds are European;
	deep-ITM American puts can legitimately mark above the European ceiling
	(early-exercise premium) and will come back NaN.
	"""
	if t <= 0 or market_price <= 0:
		return float("nan")

	# No-arbitrage bounds for European options.
	if option_type == "C":
		lower = max(spot - strike * np.exp(-r * t), 0.0)
		upper = spot
	else:
		lower = max(strike * np.exp(-r * t) - spot, 0.0)
		upper = strike * np.exp(-r * t)
	if market_price < lower - 1e-6 or market_price > upper + 1e-6:
		return float("nan")

	def objective(sigma: float) -> float:
		return float(bs_price(spot, strike, t, sigma, r, option_type)) - market_price

	try:
		return float(brentq(objective, 1e-4, 5.0, maxiter=100, xtol=1e-6))
	except (ValueError, RuntimeError):
		# Brent can't bracket when the market price is essentially at the
		# intrinsic floor (deep ITM, time value ≈ 0). Returning σ→0 lets the
		# downstream pricer treat the option as a delta-1 forward instead of
		# dropping the position entirely.
		if abs(market_price - lower) < 1e-4:
			return 1e-4
		return float("nan")
