"""Estimate a correlation matrix from historical prices, with shrinkage.

The pipeline:
* compute daily log returns from close prices
* estimate sample correlation
* shrink toward the constant-correlation target (Ledoit-Wolf)
* apply user overrides

Volatilities are *not* taken from history — those come from the user's
scenarios. History is only used for the cross-asset correlation structure.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from kellyfolio.models import CorrelationOverride


def historical_correlation(
	prices: pd.DataFrame,
	tickers: list[str],
	*,
	shrinkage: float | None = None,
) -> np.ndarray:
	"""Return an N×N correlation matrix in the order of ``tickers``.

	``prices`` columns may be a superset of ``tickers``. Missing columns get a
	correlation of 0 to everyone except themselves (1 on the diagonal).
	``shrinkage`` of None means auto via the Ledoit-Wolf closed form.
	"""
	n = len(tickers)
	corr = np.eye(n)
	if n == 0:
		return corr

	available = [t for t in tickers if t in prices.columns]
	if len(available) < 2:
		return corr

	log_rets = np.log(prices[available]).diff()
	# Keep only tickers with enough non-degenerate history. A constant or
	# single-point series (illiquid / freshly-listed name) yields NaN
	# correlations that, via the constant-correlation target's mean, would
	# poison the *entire* matrix. Dropped names stay at the identity default
	# (uncorrelated to everyone) rather than taking down the whole run.
	good = [
		t for t in available
		if log_rets[t].notna().sum() >= 5 and (log_rets[t].std(skipna=True) or 0.0) > 0
	]
	if len(good) < 2:
		return corr

	returns = log_rets[good].dropna(how="all")
	sample = returns.corr().to_numpy()
	# Residual NaNs (e.g. a pair with too little overlap) → treat as uncorrelated.
	sample = np.nan_to_num(sample, nan=0.0)
	np.fill_diagonal(sample, 1.0)

	if shrinkage is None:
		shrinkage = _lw_shrinkage_intensity(returns.to_numpy())
	target = _constant_corr_target(sample)
	shrunk = shrinkage * target + (1 - shrinkage) * sample
	np.fill_diagonal(shrunk, 1.0)

	idx = {t: i for i, t in enumerate(good)}
	for i, ti in enumerate(tickers):
		if ti not in idx:
			continue
		for j, tj in enumerate(tickers):
			if tj in idx:
				corr[i, j] = shrunk[idx[ti], idx[tj]]
	return corr


def apply_overrides(
	corr: np.ndarray,
	tickers: list[str],
	overrides: list[CorrelationOverride],
) -> np.ndarray:
	"""Return ``corr`` with user-specified pair correlations enforced symmetrically.

	Pathological override sets (e.g. ρ(A,B)=ρ(A,C)=0.99 with ρ(B,C)=−0.99) can
	break positive-semi-definiteness. The result is projected to the nearest
	PSD correlation matrix so downstream Cholesky never crashes silently.
	"""
	idx = {t: i for i, t in enumerate(tickers)}
	out = corr.copy()
	touched = False
	for o in overrides:
		a, b = o.pair
		if a not in idx or b not in idx:
			continue
		i, j = idx[a], idx[b]
		out[i, j] = out[j, i] = o.rho
		touched = True
	return _nearest_psd_correlation(out) if touched else out


def _nearest_psd_correlation(corr: np.ndarray, eps: float = 1e-8) -> np.ndarray:
	"""Project a symmetric matrix to the nearest PSD correlation matrix.

	No-op when the input is already PSD — preserves exact values so downstream
	consumers (and tests) don't see floating-point churn from spectral round-trips.
	"""
	sym = (corr + corr.T) / 2
	w, v = np.linalg.eigh(sym)
	if w.min() >= eps:
		return corr
	w_clipped = np.maximum(w, eps)
	repaired = v @ np.diag(w_clipped) @ v.T
	d = np.sqrt(np.diag(repaired))
	if np.any(d <= 0):
		return np.eye(corr.shape[0])
	return repaired / np.outer(d, d)


def covariance(corr: np.ndarray, sigmas: np.ndarray) -> np.ndarray:
	"""Combine a correlation matrix with a per-asset σ vector into Σ."""
	return corr * np.outer(sigmas, sigmas)


def condition_number(corr: np.ndarray) -> float:
	"""2-norm condition number of a correlation matrix, robustly.

	Uses the symmetric eigensolver (more stable than SVD, which can raise
	"SVD did not converge"); returns +inf for a singular/degenerate matrix and
	is wrapped so a diagnostic can never abort a caller.
	"""
	if corr.shape[0] < 2:
		return 1.0
	try:
		eig = np.linalg.eigvalsh(corr)
	except np.linalg.LinAlgError:
		return float("inf")
	lo, hi = float(eig.min()), float(eig.max())
	if not (np.isfinite(lo) and np.isfinite(hi)) or lo <= 1e-12:
		return float("inf")
	return hi / lo


def _constant_corr_target(sample: np.ndarray) -> np.ndarray:
	"""Identity diagonal + average off-diagonal correlation everywhere else."""
	n = sample.shape[0]
	if n < 2:
		return sample.copy()
	mask = ~np.eye(n, dtype=bool)
	avg = sample[mask].mean()
	target = np.full_like(sample, avg)
	np.fill_diagonal(target, 1.0)
	return target


def _lw_shrinkage_intensity(returns: np.ndarray) -> float:
	"""Ledoit-Wolf closed-form shrinkage intensity for the constant-correlation target.

	Implements Theorem 3.1 of "Honey, I Shrunk the Sample Covariance Matrix"
	(Ledoit & Wolf 2004) for the equicorrelation prior F. Returns the
	asymptotically MSE-optimal δ ∈ [0, 1] for shrinking the sample covariance
	toward F. Computed in covariance space (the shape of the optimal δ is
	target-specific, not whether you shrink S or its standardised form); the
	caller applies the same δ to the correlation matrices. The correlation-space
	δ differs at higher order (Schäfer & Strimmer 2005) but coincides when asset
	σ magnitudes are similar.

	Degenerate cases that short-circuit to a neutral 0.5:
	  - T < 5 or n < 2 (not enough rows/columns to estimate fourth moments)
	  - any σ² ≤ 0 (constant series; correlation is undefined)
	Note: for n == 2 the CC target collapses to the sample (γ̂ = 0) and the
	function returns 0.0 — no shrinkage is the only sensible answer when prior
	and sample coincide.
	"""
	mask = ~np.isnan(returns).any(axis=1)
	y = returns[mask]
	t, n = y.shape
	if t < 5 or n < 2:
		return 0.5

	y_c = y - y.mean(axis=0)
	s = (y_c.T @ y_c) / t
	sig2 = np.diag(s)
	if np.any(sig2 <= 0):
		return 0.5
	sigma = np.sqrt(sig2)
	outer_sig = np.outer(sigma, sigma)
	corr = s / outer_sig
	off = ~np.eye(n, dtype=bool)
	r_bar = float(corr[off].mean())

	f = r_bar * outer_sig
	np.fill_diagonal(f, sig2)

	# π̂ = Σ_{i,j} π̂_ij, where π̂_ij = E_t[(y_it·y_jt - s_ij)²] = E_t[y_it²·y_jt²] - s_ij²
	y2 = y_c ** 2
	pi_mat = (y2.T @ y2) / t - s ** 2
	pi_hat = float(pi_mat.sum())

	# γ̂ = ||F − S||²_F
	gamma_hat = float(((f - s) ** 2).sum())
	if gamma_hat <= 0:
		return 0.0

	# ρ̂ = Σ_i π̂_ii + Σ_{i≠j} (r̄/2) · [√(s_jj/s_ii)·ϑ̂_ii,ij + √(s_ii/s_jj)·ϑ̂_jj,ij]
	# ϑ̂_ii,ij = E_t[(y_it² − s_ii) · (y_it·y_jt − s_ij)]
	theta = np.zeros((n, n))
	for i in range(n):
		a = y2[:, i] - sig2[i]
		b = y_c[:, i:i + 1] * y_c - s[i:i + 1, :]
		theta[i, :] = (a[:, None] * b).mean(axis=0)

	ratio = sigma[None, :] / sigma[:, None]  # ratio[i,j] = σ_j / σ_i
	cross = ratio * theta + ratio.T * theta.T
	np.fill_diagonal(cross, 0.0)
	rho_hat = float(np.diag(pi_mat).sum() + (r_bar / 2) * cross.sum())

	kappa = (pi_hat - rho_hat) / gamma_hat
	return float(max(0.0, min(1.0, kappa / t)))
