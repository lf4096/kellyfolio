"""Monte Carlo terminal-price simulation for the rebalance horizon.

Each underlying gets ``n_paths`` end-of-horizon price samples. The full path
collapses to a single end-point — sufficient because:

* For options expiring AFTER T_rebal: P&L at T_rebal only depends on the
  underlying's price at T_rebal (and the IV assumption, see ``payoff``).
* For options expiring BEFORE T_rebal: they are approximated via terminal
  sampling at T_rebal (a known limitation; a future revision can pin them at
  expiry via a second time slice).

View types:

* ``continuous`` — log-return ~ Normal(μ_T, σ_T²) (optionally shape-warped),
  scaled from the user's view horizon to T_rebal.
* ``event`` — single discrete distribution of prices at the event date.
  If the event falls inside [as_of, T_rebal] it determines the terminal
  return; otherwise the underlying drifts with a passive Gaussian step
  (σ from history) and the event is ignored in this window.
* ``composite`` — continuous baseline plus independent multiplicative jumps
  at each event date that falls inside the window.

Correlation: applied to the continuous Gaussian component via Cholesky of
the supplied matrix. Event jumps are independent across underlyings — by
design, cross-asset linkage only flows through the covariance.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import numpy as np

from kellyfolio.core import shape
from kellyfolio.models import Event, Scenario, Underlying

_CALENDAR_DAYS_PER_YEAR = 365.0


@dataclass
class SimSpec:
	ticker: str
	spot: float
	view: Underlying | None         # None → use passive (sigma_passive_annual)
	sigma_passive_annual: float     # historical σ fallback


def simulate_terminal_prices(
	specs: list[SimSpec],
	as_of: date,
	horizon_days: int,
	corr_matrix: np.ndarray,
	*,
	n_paths: int = 10_000,
	seed: int | None = 0,
	trading_days_per_year: int = 252,
	distribution: str = "normal",
	shape_scaling: str = "none",
) -> dict[str, np.ndarray]:
	"""Return ``{ticker: terminal_price_array (n_paths,)}``.

	``distribution`` selects how each continuous marginal is shaped beyond μ/σ:
	"normal" samples the plain Gaussian; "cornish_fisher" warps it to
	approximately match the view's skew/kurtosis (shrunk to the expansion's
	validity region); "johnson" applies a Johnson SU/SB transform matching
	both moments exactly. See ``kellyfolio.core.shape``.

	``shape_scaling`` controls how the view's skew/kurtosis transfer to the
	rebalance window: "none" passes them through unscaled; "cumulant" applies
	i.i.d.-increment scaling (skew/√s, exkurt/s with s = T_rebal/T_view), so a
	window shorter than the view horizon carries MORE shape.
	"""
	if not specs:
		return {}
	if shape_scaling not in {"none", "cumulant"}:
		raise ValueError(f"unknown shape_scaling {shape_scaling!r}")

	rng = np.random.default_rng(seed)
	n = len(specs)

	# Per-asset continuous moments for log-returns over the rebalance window.
	mu_T = np.zeros(n)
	sigma_T = np.zeros(n)
	skew = np.zeros(n)
	exkurt = np.zeros(n)
	use_discrete_event = [False] * n          # ticker uses a pure-event distribution
	for i, s in enumerate(specs):
		mu_T[i], sigma_T[i], skew[i], exkurt[i], use_discrete_event[i] = _continuous_moments(
			s, as_of, horizon_days, trading_days_per_year, shape_scaling=shape_scaling
		)

	# Correlated Gaussian shocks (only the continuous part is correlated).
	z = _correlated_standard_normal(rng, corr_matrix, n_paths, n)
	if distribution not in {"normal", "cornish_fisher", "johnson"}:
		raise ValueError(f"unknown distribution {distribution!r}")
	if distribution != "normal":
		for i in range(n):
			if abs(skew[i]) <= 1e-6 and abs(exkurt[i]) <= 1e-6:
				continue
			if distribution == "johnson":
				fit = shape.fit_johnson(skew[i], exkurt[i])
				if fit is not None:
					z[:, i] = shape.johnson_warp(z[:, i], fit)
					continue
				# Johnson couldn't match this shape — fall back to CF (it logs).
			z[:, i] = shape.cf_warp(z[:, i], skew[i], exkurt[i])
	cont_lr = mu_T + sigma_T * z                  # (n_paths, n)

	# Layer in events / pure-event replacements per ticker.
	for i, s in enumerate(specs):
		view = s.view
		if view is None:
			continue
		if view.view_type == "event":
			if use_discrete_event[i]:
				# Replace continuous component with discrete scenario sampling.
				assert view.scenarios is not None
				cont_lr[:, i] = _sample_terminal_log_returns(
					rng, view.scenarios, s.spot, n_paths
				)
		elif view.view_type == "composite":
			# Add multiplicative jumps for each in-window event.
			for ev in (view.events or []):
				if not _in_window(ev.date, as_of, horizon_days):
					continue
				cont_lr[:, i] += _sample_event_log_shocks(rng, ev, n_paths)

	# Convert log-returns to terminal prices.
	out: dict[str, np.ndarray] = {}
	for i, s in enumerate(specs):
		out[s.ticker] = s.spot * np.exp(cont_lr[:, i])
	return out


def _continuous_moments(
	spec: SimSpec,
	as_of: date,
	horizon_days: int,
	trading_days_per_year: int,
	*,
	shape_scaling: str = "none",
) -> tuple[float, float, float, float, bool]:
	"""Return (μ_T, σ_T, skew, excess_kurtosis, pure_event_replace).

	μ_T and σ_T are scaled to the rebalance horizon; skew/kurtosis follow
	``shape_scaling``: "none" passes the view-shape moments through unscaled
	(an approximation that understates shape at windows shorter than the view
	horizon), "cumulant" applies the i.i.d.-increment scaling (see
	``_scale_shape``). They are 0 for passive/event legs that have no
	continuous scenario shape.

	``pure_event_replace`` is True when an ``event`` view's event date is
	inside the rebalance window — in that case the continuous component is
	later discarded and replaced by discrete sampling.
	"""
	view = spec.view
	# Passive σ: de-annualize the (trading-day-annualized) σ to the horizon. The
	# horizon is in CALENDAR days, so convert it to trading days first; the
	# trading-day basis then cancels, leaving √(horizon_days / 365). This keeps
	# the passive leg consistent with the calendar-day view-horizon scaling
	# below.
	trading_days_in_horizon = horizon_days * trading_days_per_year / _CALENDAR_DAYS_PER_YEAR
	passive_sigma_T = spec.sigma_passive_annual * math.sqrt(
		trading_days_in_horizon / trading_days_per_year
	)

	if view is None or view.view_type not in {"continuous", "event", "composite"}:
		return 0.0, passive_sigma_T, 0.0, 0.0, False

	if view.view_type == "continuous":
		assert view.view_horizon and view.scenarios
		mu_view, sigma_view, skew, exkurt = _moments_from_scenarios(view.scenarios, spec.spot)
		view_days = (view.view_horizon - as_of).days
		if view_days <= 0:
			raise ValueError(f"{spec.ticker}: view_horizon must be after as_of")
		scale = horizon_days / view_days
		if shape_scaling == "cumulant":
			skew, exkurt = _scale_shape(skew, exkurt, scale)
		return mu_view * scale, sigma_view * math.sqrt(scale), skew, exkurt, False

	if view.view_type == "event":
		assert view.view_horizon
		if _in_window(view.view_horizon, as_of, horizon_days):
			return 0.0, 0.0, 0.0, 0.0, True
		# Event is outside window: passive walk in the meantime.
		return 0.0, passive_sigma_T, 0.0, 0.0, False

	# composite
	assert view.continuous
	mu_view, sigma_view, skew, exkurt = _moments_from_scenarios(view.continuous.scenarios, spec.spot)
	view_days = (view.continuous.view_horizon - as_of).days
	if view_days <= 0:
		raise ValueError(f"{spec.ticker}: composite continuous.view_horizon must be after as_of")
	scale = horizon_days / view_days
	if shape_scaling == "cumulant":
		skew, exkurt = _scale_shape(skew, exkurt, scale)
	return mu_view * scale, sigma_view * math.sqrt(scale), skew, exkurt, False


def _scale_shape(skew: float, exkurt: float, scale: float) -> tuple[float, float]:
	"""i.i.d.-increment scaling of the view shape to the rebalance window.

	Treating the view-horizon log-return as a sum of independent increments,
	cumulants κ₃/κ₄ are linear in time, so skew ~ t^(-1/2) and excess kurtosis
	~ t^(-1): a shorter window carries more shape. The scaled pair may fall
	below the feasibility bound exkurt ≥ skew² − 2 (e.g. a two-point view sits
	exactly on it); the Johnson fitter lifts such targets onto the bound and
	Cornish-Fisher shrinks, so no extra clamping is needed here.
	"""
	if scale <= 0:
		return skew, exkurt
	return skew / math.sqrt(scale), exkurt / scale


def _moments_from_scenarios(
	scenarios: list[Scenario], spot: float,
) -> tuple[float, float, float, float]:
	"""Return (mean, stdev, skewness, excess-kurtosis) of the scenario
	log-returns. Skew/kurtosis are 0 for a degenerate (zero-variance) view."""
	log_rets = [(s.p, math.log(s.price / spot)) for s in scenarios]
	mu = sum(p * r for p, r in log_rets)
	var = sum(p * (r - mu) ** 2 for p, r in log_rets)
	sigma = math.sqrt(var)
	if sigma <= 0:
		return mu, 0.0, 0.0, 0.0
	skew = sum(p * (r - mu) ** 3 for p, r in log_rets) / sigma ** 3
	exkurt = sum(p * (r - mu) ** 4 for p, r in log_rets) / sigma ** 4 - 3.0
	return mu, sigma, skew, exkurt


# Probabilities are normalized once at model-validation time
# (`models._require_probs`), so the discrete samplers can pass them through
# without re-dividing.
def _sample_terminal_log_returns(
	rng: np.random.Generator, scenarios: list[Scenario], spot: float, n: int,
) -> np.ndarray:
	probs = np.array([s.p for s in scenarios])
	values = np.array([math.log(s.price / spot) for s in scenarios])
	idx = rng.choice(len(values), size=n, p=probs)
	return values[idx]


def _sample_event_log_shocks(
	rng: np.random.Generator, event: Event, n: int,
) -> np.ndarray:
	probs = np.array([s.p for s in event.scenarios])
	values = np.array([math.log1p(s.shock_pct / 100.0) for s in event.scenarios])
	idx = rng.choice(len(values), size=n, p=probs)
	return values[idx]


def _correlated_standard_normal(
	rng: np.random.Generator, corr: np.ndarray, n_paths: int, n: int,
) -> np.ndarray:
	"""Return (n_paths, n) draws with the given correlation structure."""
	if n == 0:
		return np.zeros((n_paths, 0))
	if n == 1:
		return rng.standard_normal((n_paths, 1))
	chol = _safe_cholesky(corr)
	return rng.standard_normal((n_paths, n)) @ chol.T


def _safe_cholesky(corr: np.ndarray) -> np.ndarray:
	"""Cholesky with an eigh-based PSD-repair fallback.

	Belt-and-suspenders: ``correlate.apply_overrides`` already projects to PSD,
	but the historical sample path can still throw off Cholesky on
	rank-deficient or severely ill-conditioned matrices. Retry after
	eigenvalue clipping.
	"""
	n = corr.shape[0]
	try:
		return np.linalg.cholesky(corr + 1e-10 * np.eye(n))
	except np.linalg.LinAlgError:
		w, v = np.linalg.eigh((corr + corr.T) / 2)
		w_clipped = np.maximum(w, 1e-8)
		repaired = v @ np.diag(w_clipped) @ v.T
		d = np.sqrt(np.diag(repaired))
		repaired = repaired / np.outer(d, d)
		return np.linalg.cholesky(repaired + 1e-10 * np.eye(n))


def _in_window(d: date, as_of: date, horizon_days: int) -> bool:
	delta = (d - as_of).days
	return 0 <= delta <= horizon_days
