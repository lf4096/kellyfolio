"""Johnson SU/SB moment-matching: accuracy, branch selection, monotonicity."""

import math

import numpy as np
import pytest

from kellyfolio.core import shape
from kellyfolio.models import GlobalConfig, ViewsFile


# (skew, exkurt) targets spanning both Johnson branches. The first is the kind
# of shape a bounded multi-scenario view produces — below the lognormal line,
# where Cornish-Fisher can apply only part of the skew.
TARGETS = [
	(-0.6826, 0.1591),   # SB region (bounded multi-scenario view)
	(0.5, 2.0),          # SU region
	(-1.0, 6.0),         # SU, extreme
	(0.0, 1.5),          # symmetric leptokurtic -> SU
	(0.3, -0.5),         # platykurtic -> SB
	(1.5, 4.0),          # large skew
]


@pytest.mark.parametrize("skew,exkurt", TARGETS)
def test_fit_johnson_matches_targets(skew, exkurt):
	fit = shape.fit_johnson(skew, exkurt)
	assert fit is not None
	assert abs(fit.skew - skew) < 1e-3
	assert abs(fit.exkurt - exkurt) < 1e-3


@pytest.mark.parametrize("skew,exkurt", TARGETS)
def test_johnson_warp_standardized_and_monotone(skew, exkurt):
	fit = shape.fit_johnson(skew, exkurt)
	rng = np.random.default_rng(3)
	z = rng.standard_normal(400_000)
	w = shape.johnson_warp(z, fit)
	assert abs(float(w.mean())) < 0.01
	assert abs(float(w.std()) - 1.0) < 0.01
	order = np.argsort(z)
	assert np.all(np.diff(w[order]) >= 0)         # rank-preserving transform


def test_fit_johnson_branch_selection():
	# Below the lognormal line -> SB; above -> SU.
	assert shape.fit_johnson(-0.6826, 0.1591).form == "sb"
	assert shape.fit_johnson(-0.68, 2.0).form == "su"


def test_fit_johnson_negligible_shape_is_none():
	assert shape.fit_johnson(0.0, 0.0) is None
	assert shape.fit_johnson(1e-9, -1e-9) is None


def test_fit_johnson_symmetric_high_kurtosis_exact():
	# Symmetric leptokurtic targets can trap a naive solver at a spuriously
	# skewed local minimum. Must be exact thanks to the γ=0 seed and Newton
	# multi-starts.
	for kurt in (15.0, 30.0):
		fit = shape.fit_johnson(0.0, kurt)
		assert fit is not None
		assert abs(fit.skew) < 1e-3
		assert abs(fit.exkurt - kurt) < 1e-3


def test_fit_johnson_never_returns_a_bad_fit():
	# The headline guarantee: across the feasible plane fit_johnson either
	# matches within tolerance or returns None (caller falls back to CF) — it
	# never silently returns a fit far from the target.
	for skew in np.linspace(-2.0, 2.0, 17):
		for exkurt in np.linspace(-1.0, 9.0, 21):
			if exkurt < skew ** 2 - 2.0 + 0.05:      # at/below the theoretical bound
				continue
			fit = shape.fit_johnson(skew, exkurt)
			if fit is None:
				continue
			err = math.hypot(fit.skew - skew, fit.exkurt - exkurt)
			assert err <= shape._ACCEPT_TOL + 1e-9, f"silent bad fit at ({skew},{exkurt}): err={err}"


# --- SU analytic moments ------------------------------------------------------


@pytest.mark.parametrize("gamma,delta", [(1.0, 1.5), (-0.7, 2.5), (0.0, 1.2), (2.0, 0.9)])
def test_su_analytic_moments_match_quadrature(gamma, delta):
	# In this benign (γ, δ) regime the 96-point GH quadrature is accurate, so
	# the closed forms must agree with it tightly. (Sample-moment comparison is
	# useless for kurtosis: its estimator variance is driven by the 8th moment.)
	analytic = shape._johnson_moments("su", gamma, delta)
	quad = shape._standardized_moments(shape._johnson_t(shape._GH_X, "su", gamma, delta))
	for a, q in zip(analytic, quad):
		assert a == pytest.approx(q, rel=1e-6, abs=1e-8)


def test_su_analytic_moments_match_sample_mean_sd():
	gamma, delta = 1.0, 1.5
	mean, sd, _, _ = shape._johnson_moments("su", gamma, delta)
	rng = np.random.default_rng(11)
	z = rng.standard_normal(2_000_000)
	y = np.sinh((z - gamma) / delta)
	assert mean == pytest.approx(float(y.mean()), abs=0.02)
	assert sd == pytest.approx(float(y.std()), rel=0.02)


def test_su_analytic_moments_symmetric_is_exactly_symmetric():
	mean, sd, skew, _ = shape._johnson_moments("su", 0.0, 1.3)
	assert mean == 0.0
	assert skew == 0.0
	assert sd > 0


def test_su_analytic_moments_overflow_returns_invalid_sentinel():
	# Tiny δ / huge |γ| would overflow float range; must reject, not raise.
	for gamma, delta in [(5.0, 0.05), (0.0, 0.02), (10.0, 0.05)]:
		_, sd, _, _ = shape._johnson_moments("su", gamma, delta)
		assert sd == 0.0


# --- Cornish-Fisher -------------------------------------------------------------


def test_cf_moments_match_warp_and_differ_from_coefficients():
	# (0.2, 0.5) is inside the monotone region, so cf_applied keeps it as-is and
	# the warp uses exactly these coefficients.
	s, k = 0.2, 0.5
	assert shape.cf_applied(s, k) == pytest.approx((s, k))
	real_skew, real_exkurt = shape.cf_moments(s, k)

	rng = np.random.default_rng(5)
	z = rng.standard_normal(2_000_000)
	w = shape.cf_warp(z, s, k)
	samp_skew = float(((w - w.mean()) ** 3).mean() / w.std() ** 3)
	samp_exkurt = float(((w - w.mean()) ** 4).mean() / w.std() ** 4 - 3.0)

	assert abs(real_skew - samp_skew) < 0.02
	assert abs(real_exkurt - samp_exkurt) < 0.05
	# Realized skew is NOT the nominal coefficient — the polynomial feeds back
	# into lower moments and the re-standardization rescales them.
	assert abs(real_skew - s) > 1e-3


def test_cf_applied_shrinks_invalid_shapes():
	# Valid region: applied as-is.
	s, k = shape.cf_applied(0.2, 0.5)
	assert (s, k) == pytest.approx((0.2, 0.5))
	# This bounded-view shape is outside the monotone region: both moments shrink.
	s, k = shape.cf_applied(-0.6826, 0.1591)
	assert abs(s) < 0.6826 and s < 0
	assert 0 < k < 0.1591


# --- config plumbing ----------------------------------------------------------


def test_effective_distribution_back_compat():
	# Nothing set → the modern default (johnson: exact shape, safe CF fallback).
	assert GlobalConfig().effective_distribution() == "johnson"
	# The legacy flag, when explicitly set, still maps exactly as before.
	assert GlobalConfig(higher_moment_matching=True).effective_distribution() == "cornish_fisher"
	assert GlobalConfig(higher_moment_matching=False).effective_distribution() == "normal"
	assert GlobalConfig(view_distribution="normal").effective_distribution() == "normal"
	# Explicit setting wins over the legacy flag.
	cfg = GlobalConfig(higher_moment_matching=True, view_distribution="normal")
	assert cfg.effective_distribution() == "normal"


def test_views_file_passes_distribution_through():
	cfg = ViewsFile(view_distribution="johnson").global_config()
	assert cfg.effective_distribution() == "johnson"
