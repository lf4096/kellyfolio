"""Shape-matching transforms for the continuous Monte Carlo marginals.

Given the (skew, excess-kurtosis) of a view's scenario log-returns, build a
monotone transform W of a standard normal Z such that W(Z) has mean 0, unit
variance, and (approximately or exactly) the target higher moments. The
simulator applies W to the correlated Gaussian draws, so the copula is
untouched regardless of the chosen method.

Methods:

* ``cornish_fisher`` — polynomial quantile expansion. Cheap, but only valid on
  a subset of (skew, kurt); outside it both moments are shrunk toward 0 until
  the map is monotone (partial shape application).
* ``johnson`` — Johnson SU/SB system. T(Z) = sinh((Z−γ)/δ) (SU, unbounded) or
  logistic((Z−γ)/δ) (SB, bounded). The (γ, δ) pair is solved numerically so
  the standardized transform matches skew AND kurtosis exactly; the SU/SB
  branch is picked by the target's position relative to the lognormal line in
  the (β₁, β₂) plane. Covers every feasible moment pair.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass

import numpy as np

log = logging.getLogger(__name__)

# Probabilists' Gauss-Hermite rule: E[g(Z)] = Σ wᵢ·g(xᵢ) / √(2π). Shared by the
# Johnson SB solver and the Cornish-Fisher realized-moment helper (the SU
# branch uses closed-form moments instead).
_GH_N = 96
_GH_X, _GH_W = np.polynomial.hermite_e.hermegauss(_GH_N)
_GH_W = _GH_W / math.sqrt(2.0 * math.pi)


def _standardized_moments(values: np.ndarray) -> tuple[float, float, float, float]:
	"""(mean, sd, skew, excess-kurtosis) of a g(Z) sample under the GH weights."""
	m1 = float(_GH_W @ values)
	c = values - m1
	m2 = float(_GH_W @ c ** 2)
	if m2 <= 0 or not math.isfinite(m2):
		return m1, 0.0, 0.0, 0.0
	sd = math.sqrt(m2)
	m3 = float(_GH_W @ c ** 3)
	m4 = float(_GH_W @ c ** 4)
	try:
		skew = m3 / sd ** 3
		exkurt = m4 / sd ** 4 - 3.0
	except OverflowError:
		return m1, 0.0, 0.0, 0.0
	if not (math.isfinite(skew) and math.isfinite(exkurt)):
		return m1, 0.0, 0.0, 0.0
	return m1, sd, skew, exkurt


# --- Cornish-Fisher ----------------------------------------------------------

# Clamp the higher moments to a modest box (a handful of scenario points keeps
# them small anyway). Clamping alone does NOT guarantee monotonicity — see
# cf_applied.
CF_MAX_SKEW = 1.0
CF_MIN_EXKURT = -1.0
CF_MAX_EXKURT = 6.0


def cf_is_monotone(s: float, k: float, zmax: float = 4.0) -> bool:
	"""Whether the Cornish-Fisher map z→w is strictly increasing over |z|≤zmax.

	w'(z) = 1 + z·s/3 + (z²−1)·k/8 − (6z²−5)·s²/36 is quadratic in z, so its
	minimum over the interval sits at an endpoint or the vertex — exact check.
	"""
	a = k / 8.0 - s * s / 6.0
	b = s / 3.0
	c = 1.0 - k / 8.0 + 5.0 * s * s / 36.0

	def deriv(z: float) -> float:
		return (a * z + b) * z + c

	lo = min(deriv(-zmax), deriv(zmax))
	if a > 0.0:
		zv = -b / (2.0 * a)
		if -zmax < zv < zmax:
			lo = min(lo, deriv(zv))
	return lo > 0.0


def cf_applied(skew: float, exkurt: float) -> tuple[float, float] | None:
	"""The (s, k) the Cornish-Fisher warp actually applies: clamped, then both
	shrunk toward 0 by the largest factor keeping the map monotone. None when
	no warp applies (negligible shape, or even a tiny amount would fold)."""
	s = max(-CF_MAX_SKEW, min(CF_MAX_SKEW, skew))
	k = max(CF_MIN_EXKURT, min(CF_MAX_EXKURT, exkurt))
	if abs(s) < 1e-6 and abs(k) < 1e-6:
		return None
	lam = 1.0
	while lam > 1e-3 and not cf_is_monotone(s * lam, k * lam):
		lam -= 0.05
	if lam <= 1e-3:
		return None
	return s * lam, k * lam


def cf_warp(z: np.ndarray, skew: float, exkurt: float) -> np.ndarray:
	"""Warp standard-normal draws via Cornish-Fisher, re-standardized to
	mean 0 / var 1 so the caller's σ stays the realized standard deviation."""
	applied = cf_applied(skew, exkurt)
	if applied is None:
		if abs(skew) > 1e-6 or abs(exkurt) > 1e-6:
			log.warning(
				"Cornish-Fisher cannot apply any of skew=%.4f exkurt=%.4f "
				"(the map folds even after shrinking); sampling a plain "
				"normal marginal instead",
				skew, exkurt,
			)
		std0 = z.std()
		return (z - z.mean()) / std0 if std0 > 0 else z
	s, k = applied
	w = _cf_polynomial(z, s, k)
	std = w.std()
	return (w - w.mean()) / std if std > 0 else w


def _cf_polynomial(z: np.ndarray, s: float, k: float) -> np.ndarray:
	return (
		z
		+ (z ** 2 - 1.0) * s / 6.0
		+ (z ** 3 - 3.0 * z) * k / 24.0
		- (2.0 * z ** 3 - 5.0 * z) * s ** 2 / 36.0
	)


def cf_moments(s: float, k: float) -> tuple[float, float]:
	"""Realized (skew, excess-kurtosis) of the standardized Cornish-Fisher warp
	with expansion coefficients (s, k).

	The nominal coefficients are NOT the realized moments: the cubic term feeds
	back into lower moments and the re-standardization rescales them. Callers
	that display "applied" moments must use these, not (s, k).
	"""
	_, _, skew, exkurt = _standardized_moments(_cf_polynomial(_GH_X, s, k))
	return skew, exkurt


# --- Johnson SU / SB ----------------------------------------------------------


@dataclass(frozen=True)
class JohnsonFit:
	form: str        # "su" | "sb"
	gamma: float
	delta: float
	mean: float      # E[T(Z)] — standardization offset
	sd: float        # Std[T(Z)] — standardization scale
	skew: float      # achieved (should match target to tolerance)
	exkurt: float


def _johnson_t(z: np.ndarray, form: str, gamma: float, delta: float) -> np.ndarray:
	# Clip the argument so degenerate (γ, δ) grid points during solving stay
	# finite — such regions produce huge residuals and are rejected anyway.
	u = np.clip((z - gamma) / delta, -35.0, 35.0)
	if form == "su":
		return np.sinh(u)
	# SB: logistic, bounded in (0, 1).
	return 1.0 / (1.0 + np.exp(-u))


def _johnson_moments(form: str, gamma: float, delta: float) -> tuple[float, float, float, float]:
	"""(mean, sd, skew, exkurt) of T(Z): closed form for SU, Gauss-Hermite
	quadrature for SB (which has no closed-form moments)."""
	if form == "su":
		return _su_moments(gamma, delta)
	return _standardized_moments(_johnson_t(_GH_X, form, gamma, delta))


def _su_moments(gamma: float, delta: float) -> tuple[float, float, float, float]:
	"""Exact (mean, sd, skew, exkurt) of sinh((Z−γ)/δ), Z ~ N(0,1).

	Johnson (1949) closed forms with ω = e^{1/δ²}, Ω = γ/δ:
	  mean = −√ω·sinh Ω
	  var  = ½(ω−1)(ω·cosh 2Ω + 1)
	  μ₃   = −¼√ω(ω−1)²[ω(ω+2)·sinh 3Ω + 3·sinh Ω]
	  μ₄   = ⅛(ω−1)²[ω²(ω⁴+2ω³+3ω²−3)·cosh 4Ω + 4ω²(ω+2)·cosh 2Ω + 3(2ω+1)]

	Exact where quadrature loses accuracy (small δ / large |γ| tails). Returns
	the sd=0 failure sentinel on float overflow — such (γ, δ) are astronomically
	far from any target and rejected by the solver anyway.
	"""
	try:
		w = math.exp(1.0 / (delta * delta))
		om = gamma / delta
		m1 = -math.sqrt(w) * math.sinh(om)
		m2 = 0.5 * (w - 1.0) * (w * math.cosh(2.0 * om) + 1.0)
		if m2 <= 0 or not math.isfinite(m2):
			return m1, 0.0, 0.0, 0.0
		m3 = -0.25 * math.sqrt(w) * (w - 1.0) ** 2 * (
			w * (w + 2.0) * math.sinh(3.0 * om) + 3.0 * math.sinh(om)
		)
		m4 = 0.125 * (w - 1.0) ** 2 * (
			w * w * (w ** 4 + 2.0 * w ** 3 + 3.0 * w * w - 3.0) * math.cosh(4.0 * om)
			+ 4.0 * w * w * (w + 2.0) * math.cosh(2.0 * om)
			+ 3.0 * (2.0 * w + 1.0)
		)
		skew = m3 / m2 ** 1.5
		exkurt = m4 / (m2 * m2) - 3.0
	except OverflowError:
		return 0.0, 0.0, 0.0, 0.0
	if not (math.isfinite(skew) and math.isfinite(exkurt)):
		return m1, 0.0, 0.0, 0.0
	return m1, math.sqrt(m2), skew, exkurt


def _lognormal_exkurt_at(skew: float) -> float:
	"""Excess kurtosis on the lognormal line at the given |skew|.

	The line splits the (skew², kurt) plane into the SU region (above) and SB
	region (below). Solve (w+2)·√(w−1) = |skew| for w = e^{σ²} by bisection.
	"""
	s = abs(skew)
	if s < 1e-12:
		return 0.0
	lo, hi = 1.0 + 1e-12, 2.0
	while (hi + 2.0) * math.sqrt(hi - 1.0) < s:
		hi *= 2.0
	for _ in range(200):
		mid = (lo + hi) / 2.0
		if (mid + 2.0) * math.sqrt(mid - 1.0) < s:
			lo = mid
		else:
			hi = mid
	w = (lo + hi) / 2.0
	return w ** 4 + 2.0 * w ** 3 + 3.0 * w ** 2 - 6.0


_FIT_TOL = 1e-6        # RMS moment error treated as an exact hit (accept early)
_ACCEPT_TOL = 1e-3     # max RMS moment error to accept a Johnson fit at all
_NEWTON_STARTS = 8     # multi-start: refine the best few grid seeds


def fit_johnson(skew: float, exkurt: float) -> JohnsonFit | None:
	"""Solve (γ, δ) so the standardized Johnson transform matches the target
	moments. Returns None when the shape is negligible OR when no fit within
	`_ACCEPT_TOL` is found — in the latter case a warning is logged so the
	caller can fall back to Cornish-Fisher rather than silently warping to the
	wrong shape. Targets below the theoretical bound kurt ≥ skew² − 2 are lifted
	onto it (cannot occur from a true pmf, but guard against float dust)."""
	if abs(skew) < 1e-6 and abs(exkurt) < 1e-6:
		return None
	exkurt = max(exkurt, skew ** 2 - 2.0 + 1e-3)

	# SU above the lognormal line, SB below; try the other branch as fallback.
	boundary = _lognormal_exkurt_at(skew)
	first = "su" if exkurt > boundary else "sb"
	second = "sb" if first == "su" else "su"
	best: tuple[float, JohnsonFit] | None = None
	for form in (first, second):
		res = _solve_branch(form, skew, exkurt)
		if res is None:
			continue
		err, fit = res
		if err < _FIT_TOL:
			return fit
		if best is None or err < best[0]:
			best = (err, fit)

	if best is not None and best[0] <= _ACCEPT_TOL:
		return best[1]
	log.warning(
		"Johnson fit failed for skew=%.4f exkurt=%.4f (best RMS moment error "
		"%.3g > %.0e); falling back to Cornish-Fisher",
		skew, exkurt, best[0] if best else float("inf"), _ACCEPT_TOL,
	)
	return None


def _solve_branch(form: str, skew: float, exkurt: float) -> tuple[float, JohnsonFit] | None:
	def residual(gamma: float, delta: float) -> tuple[float, float] | None:
		_, sd, sk, kt = _johnson_moments(form, gamma, delta)
		if sd <= 0 or not (math.isfinite(sk) and math.isfinite(kt)):
			return None
		return sk - skew, kt - exkurt

	# Coarse grid seeds. γ=0 is included explicitly (the exact location for a
	# symmetric target, where a stray asymmetric seed otherwise traps Newton).
	deltas = np.geomspace(0.05, 40.0, 44)
	gammas = np.unique(np.concatenate([np.linspace(-10.0, 10.0, 41), [0.0]]))
	seeds: list[tuple[float, float, float]] = []      # (sq_err, gamma, delta)
	for d in deltas:
		for g in gammas:
			r = residual(g, d)
			if r is None:
				continue
			seeds.append((r[0] ** 2 + r[1] ** 2, g, d))
	if not seeds:
		return None
	seeds.sort(key=lambda t: t[0])

	# Multi-start damped Newton from the best few seeds; keep the closest fit.
	best: tuple[float, float, float] | None = None      # (rms_err, gamma, delta)
	for _, g0, d0 in seeds[:_NEWTON_STARTS]:
		res = _newton_refine(residual, g0, d0)
		if res is not None and (best is None or res[0] < best[0]):
			best = res
	if best is None:
		return None

	final_err, g, d = best
	m1, sd, sk, kt = _johnson_moments(form, g, d)
	if sd <= 0:
		return None
	return final_err, JohnsonFit(
		form=form, gamma=g, delta=d, mean=m1, sd=sd, skew=sk, exkurt=kt,
	)


def _newton_refine(residual, g: float, d: float) -> tuple[float, float, float] | None:
	"""Damped Newton (numeric Jacobian) from a seed. Returns (rms_err, γ, δ) or
	None if the residual is undefined at the seed. δ stays positive."""
	for _ in range(80):
		r = residual(g, d)
		if r is None:
			return None
		err = r[0] ** 2 + r[1] ** 2
		if err < _FIT_TOL ** 2:
			break
		eps = 1e-6
		rg = residual(g + eps, d)
		rd = residual(g, d * (1 + eps))
		if rg is None or rd is None:
			break
		jac = np.array([
			[(rg[0] - r[0]) / eps, (rd[0] - r[0]) / (d * eps)],
			[(rg[1] - r[1]) / eps, (rd[1] - r[1]) / (d * eps)],
		])
		try:
			step = np.linalg.solve(jac, -np.array(r))
		except np.linalg.LinAlgError:
			break
		lam = 1.0
		improved = False
		while lam > 1e-4:
			g2 = g + lam * step[0]
			d2 = max(d + lam * step[1], 1e-4)
			r2 = residual(g2, d2)
			if r2 is not None and r2[0] ** 2 + r2[1] ** 2 < err:
				g, d = g2, d2
				improved = True
				break
			lam /= 2.0
		if not improved:
			break
	r = residual(g, d)
	if r is None:
		return None
	return math.sqrt(r[0] ** 2 + r[1] ** 2), g, d


def johnson_warp(z: np.ndarray, fit: JohnsonFit) -> np.ndarray:
	"""Standardized Johnson transform of standard-normal draws (mean 0, var 1
	in the population limit, exact target skew/kurtosis)."""
	return (_johnson_t(z, fit.form, fit.gamma, fit.delta) - fit.mean) / fit.sd
