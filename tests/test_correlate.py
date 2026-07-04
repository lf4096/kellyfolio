"""Historical correlation, shrinkage, and user overrides."""

import math

import numpy as np
import pandas as pd
import pytest

from kellyfolio.core import correlate
from kellyfolio.models import CorrelationOverride


def _synthetic_prices(rho: float, days: int = 200, sigma: float = 0.02, seed: int = 42) -> pd.DataFrame:
	"""Generate two price series whose daily log-returns have correlation ``rho``."""
	rng = np.random.default_rng(seed)
	z_a = rng.standard_normal(days)
	z_b = rho * z_a + math.sqrt(1 - rho * rho) * rng.standard_normal(days)
	r_a = z_a * sigma
	r_b = z_b * sigma
	idx = pd.date_range("2025-01-01", periods=days, freq="B")
	return pd.DataFrame(
		{
			"A": 100 * np.exp(np.cumsum(r_a)),
			"B": 100 * np.exp(np.cumsum(r_b)),
		},
		index=idx,
	)


# --- degenerate / illiquid series -------------------------------------------


def test_constant_series_does_not_poison_matrix():
	# A constant (illiquid) column would NaN-poison the whole matrix via the
	# constant-correlation target's mean. It must instead drop to identity.
	base = _synthetic_prices(0.5, days=120)
	df = base.copy()
	df["BAD"] = 50.0  # constant → undefined correlation
	corr = correlate.historical_correlation(df, ["A", "B", "BAD"])
	assert not np.isnan(corr).any()
	k = ["A", "B", "BAD"].index("BAD")
	assert corr[k, k] == 1.0
	assert abs(corr[k, 0]) < 1e-9 and abs(corr[k, 1]) < 1e-9  # uncorrelated
	assert corr[0, 1] > 0.15                                  # A/B still positively correlated


def test_single_point_series_is_dropped():
	# A column with a single valid price (n=1, all-NaN returns) must not crash.
	base = _synthetic_prices(0.3, days=80)
	df = base.copy()
	df["ONE"] = np.nan
	df.iloc[-1, df.columns.get_loc("ONE")] = 123.0
	corr = correlate.historical_correlation(df, ["A", "B", "ONE"])
	assert not np.isnan(corr).any()


# --- historical_correlation -------------------------------------------------


def test_recovers_planted_correlation_no_shrinkage():
	prices = _synthetic_prices(rho=0.5, days=400)
	corr = correlate.historical_correlation(prices, ["A", "B"], shrinkage=0.0)
	assert corr.shape == (2, 2)
	# Diagonal exactly 1 (after fill_diagonal).
	assert corr[0, 0] == 1.0 and corr[1, 1] == 1.0
	# Sample correlation noisy but should land near 0.5.
	assert corr[0, 1] == pytest.approx(0.5, abs=0.10)
	# Symmetric.
	assert corr[0, 1] == corr[1, 0]


def test_full_shrinkage_collapses_to_target():
	# shrinkage=1 → result equals the constant-correlation target.
	prices = _synthetic_prices(rho=0.5, days=400)
	corr = correlate.historical_correlation(prices, ["A", "B"], shrinkage=1.0)
	# For n=2 the constant-corr target's off-diagonal = sample mean off-diag.
	# The diagonal must be 1 and the result must remain symmetric and in [-1, 1].
	assert corr[0, 0] == 1.0 and corr[1, 1] == 1.0
	assert -1.0 <= corr[0, 1] <= 1.0


def test_auto_shrinkage_path_runs():
	# shrinkage=None triggers the LW closed form; verify it returns a valid
	# correlation matrix without crashing.
	prices = _synthetic_prices(rho=0.5, days=200)
	corr = correlate.historical_correlation(prices, ["A", "B"])  # shrinkage=None
	assert corr.shape == (2, 2)
	assert corr[0, 0] == 1.0
	assert -1.0 <= corr[0, 1] <= 1.0


def _block_factor_returns(days: int, seed: int) -> np.ndarray:
	"""5 assets with block-structured true correlation, heterogeneous across blocks.

	Block 1 (assets 0,1,2) share factor F1; block 2 (assets 3,4) share factor F2.
	Off-block correlations ≈ 0. The constant-correlation target is therefore a
	*misspecified* prior — shrinking too hard biases the cov estimate.
	"""
	rng = np.random.default_rng(seed)
	f1 = rng.standard_normal(days)
	f2 = rng.standard_normal(days)
	idio = rng.standard_normal((days, 5))
	loadings = np.array([0.8, 0.8, 0.8, 0.0, 0.0])
	loadings2 = np.array([0.0, 0.0, 0.0, 0.8, 0.8])
	common = f1[:, None] * loadings[None, :] + f2[:, None] * loadings2[None, :]
	return common + np.sqrt(1 - 0.64) * idio


def test_lw_closed_form_in_unit_interval():
	# Closed-form δ must be a valid convex-combination weight.
	returns = _block_factor_returns(days=300, seed=11)
	delta = correlate._lw_shrinkage_intensity(returns)
	assert 0.0 <= delta <= 1.0


def test_lw_closed_form_shrinks_more_with_less_data():
	# Asymptotic property: δ* = κ/T → 0 as T → ∞ when the target is misspecified
	# (block-factor truth ≠ constant-correlation prior). Averaging over seeds
	# hardens against single-sample noise — a stronger claim than a single run.
	deltas_long, deltas_short = [], []
	for seed in range(11, 16):
		long_r = _block_factor_returns(days=1500, seed=seed)
		short_r = _block_factor_returns(days=80, seed=seed)
		deltas_long.append(correlate._lw_shrinkage_intensity(long_r))
		deltas_short.append(correlate._lw_shrinkage_intensity(short_r))
	assert np.mean(deltas_short) > np.mean(deltas_long)
	# With block-structured truth, δ on long history stays well below 1 —
	# pulling all the way to the CC target biases off-block correlations upward.
	assert max(deltas_long) < 1.0


def test_lw_closed_form_well_specified_prior_shrinks_strongly():
	# DGP with uniform pairwise ρ ≈ CC target. With a well-specified prior the
	# bias of the target is near zero and the MSE-optimal δ approaches 1.
	# Single common factor → equicorrelated assets.
	rng = np.random.default_rng(7)
	days, n, rho = 300, 5, 0.4
	common = rng.standard_normal(days)
	idio = rng.standard_normal((days, n))
	returns = np.sqrt(rho) * common[:, None] + np.sqrt(1 - rho) * idio
	delta = correlate._lw_shrinkage_intensity(returns)
	assert delta > 0.8


def test_lw_closed_form_degenerate_inputs_fallback():
	# All-zero returns → sample variance = 0 → fall back to 0.5 (no information).
	returns = np.zeros((100, 2))
	assert correlate._lw_shrinkage_intensity(returns) == 0.5
	# Single-asset → fall back.
	rng = np.random.default_rng(0)
	assert correlate._lw_shrinkage_intensity(rng.standard_normal((100, 1))) == 0.5


def test_lw_closed_form_n2_returns_zero():
	# n=2 CC target collapses to S (the single off-diagonal entry equals r̄ by
	# definition), so γ̂ = 0 and the function returns 0 — no shrinkage is the
	# only sensible answer when prior and sample coincide.
	returns = _block_factor_returns(days=300, seed=11)[:, :2]
	assert correlate._lw_shrinkage_intensity(returns) == 0.0


def test_missing_ticker_gets_independent_default():
	# 'B' has no column → corr[B, others] = 0, corr[B, B] = 1.
	prices = pd.DataFrame({"A": [100, 101, 102, 103, 104]})
	corr = correlate.historical_correlation(prices, ["A", "B"])
	assert corr[0, 0] == 1.0
	assert corr[1, 1] == 1.0
	assert corr[0, 1] == 0.0
	assert corr[1, 0] == 0.0


def test_single_available_ticker_returns_identity():
	# With fewer than 2 available columns, sample correlation isn't defined;
	# function returns identity for the requested order.
	prices = pd.DataFrame({"A": [100, 101, 102]})
	corr = correlate.historical_correlation(prices, ["A"])
	assert corr.shape == (1, 1)
	assert corr[0, 0] == 1.0


def test_empty_tickers_returns_empty_identity():
	corr = correlate.historical_correlation(pd.DataFrame(), [])
	assert corr.shape == (0, 0)


# --- apply_overrides --------------------------------------------------------


def test_apply_overrides_enforces_symmetric_rho():
	corr = np.eye(2)
	overrides = [CorrelationOverride(pair=("A", "B"), rho=0.7)]
	out = correlate.apply_overrides(corr, ["A", "B"], overrides)
	assert out[0, 1] == 0.7
	assert out[1, 0] == 0.7
	# Diagonal untouched.
	assert out[0, 0] == 1.0


def test_apply_overrides_ignores_unknown_pair():
	corr = np.eye(2)
	overrides = [CorrelationOverride(pair=("X", "Y"), rho=0.9)]
	out = correlate.apply_overrides(corr, ["A", "B"], overrides)
	assert np.array_equal(out, np.eye(2))


def test_apply_overrides_does_not_mutate_input():
	corr = np.eye(2)
	overrides = [CorrelationOverride(pair=("A", "B"), rho=0.5)]
	correlate.apply_overrides(corr, ["A", "B"], overrides)
	assert np.array_equal(corr, np.eye(2))


def test_apply_overrides_repairs_non_psd_matrix():
	# Pathological override set: ρ(A,B)=ρ(A,C)=0.99, ρ(B,C)=−0.99 breaks PSD
	# (the determinant of the resulting 3×3 is negative). Without the repair,
	# Cholesky downstream would crash with LinAlgError.
	corr = np.eye(3)
	overrides = [
		CorrelationOverride(pair=("A", "B"), rho=0.99),
		CorrelationOverride(pair=("A", "C"), rho=0.99),
		CorrelationOverride(pair=("B", "C"), rho=-0.99),
	]
	out = correlate.apply_overrides(corr, ["A", "B", "C"], overrides)
	# Result is now PSD: smallest eigenvalue ≥ 0.
	eigvals = np.linalg.eigvalsh(out)
	assert eigvals.min() >= 0.0
	# Diagonal stays 1 (still a valid correlation matrix).
	assert np.allclose(np.diag(out), 1.0)
	# Cholesky doesn't raise.
	np.linalg.cholesky(out + 1e-10 * np.eye(3))


def test_apply_overrides_psd_input_preserves_exact_values():
	# Single override yielding a PSD matrix → no spectral round-trip, exact values.
	corr = np.eye(3)
	overrides = [CorrelationOverride(pair=("A", "B"), rho=0.7)]
	out = correlate.apply_overrides(corr, ["A", "B", "C"], overrides)
	assert out[0, 1] == 0.7
	assert out[1, 0] == 0.7


# --- covariance helper ------------------------------------------------------


def test_covariance_assembles_correctly():
	corr = np.array([[1.0, 0.5], [0.5, 1.0]])
	sigmas = np.array([0.2, 0.3])
	cov = correlate.covariance(corr, sigmas)
	assert cov[0, 0] == pytest.approx(0.04)
	assert cov[1, 1] == pytest.approx(0.09)
	assert cov[0, 1] == pytest.approx(0.5 * 0.2 * 0.3)
	assert cov[1, 0] == cov[0, 1]
