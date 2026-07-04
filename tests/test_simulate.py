"""Monte Carlo terminal-price simulation: stat properties, correlation, errors."""

import math
from datetime import date, timedelta

import numpy as np
import pytest

from kellyfolio.core import simulate
from kellyfolio.core.simulate import SimSpec
from kellyfolio.models import (
	ContinuousView,
	Event,
	EventShock,
	Scenario,
	Underlying,
)


TODAY = date(2026, 6, 4)


# --- continuous view --------------------------------------------------------


def _continuous_spec(ticker="X", spot=100.0, bull_price=120.0, bear_price=100.0):
	"""Symmetric two-scenario view 1 year out."""
	view = Underlying(
		ticker=ticker,
		view_type="continuous",
		view_horizon=TODAY + timedelta(days=365),
		scenarios=[Scenario(p=0.5, price=bull_price), Scenario(p=0.5, price=bear_price)],
	)
	return SimSpec(ticker=ticker, spot=spot, view=view, sigma_passive_annual=0.20)


# --- higher-moment matching --------------------------------------------------


def _fat_tail_spec(ticker="F", spot=100.0):
	"""Concentrated middle + small-probability extremes -> high kurtosis."""
	view = Underlying(
		ticker=ticker, view_type="continuous",
		view_horizon=TODAY + timedelta(days=365),
		scenarios=[
			Scenario(p=0.90, price=100.0),
			Scenario(p=0.05, price=150.0),
			Scenario(p=0.05, price=67.0),
		],
	)
	return SimSpec(ticker=ticker, spot=spot, view=view, sigma_passive_annual=0.2)


def _skewed_spec(ticker="S", spot=100.0):
	"""Far, low-probability right tail -> positive skew."""
	view = Underlying(
		ticker=ticker, view_type="continuous",
		view_horizon=TODAY + timedelta(days=365),
		scenarios=[
			Scenario(p=0.85, price=100.0),
			Scenario(p=0.05, price=200.0),
			Scenario(p=0.10, price=90.0),
		],
	)
	return SimSpec(ticker=ticker, spot=spot, view=view, sigma_passive_annual=0.2)


def _std_moments(prices, spot):
	lr = np.log(prices / spot)
	z = (lr - lr.mean()) / lr.std()
	return float(np.mean(z ** 3)), float(np.mean(z ** 4) - 3.0)


def test_higher_moments_off_stays_gaussian():
	out = simulate.simulate_terminal_prices(
		[_fat_tail_spec()], TODAY, 365, np.eye(1), n_paths=80_000, seed=7,
	)
	_, exkurt = _std_moments(out["F"], 100.0)
	assert abs(exkurt) < 0.3                      # plain normal: thin tails


def test_higher_moments_matches_kurtosis():
	out = simulate.simulate_terminal_prices(
		[_fat_tail_spec()], TODAY, 365, np.eye(1), n_paths=80_000, seed=7,
		distribution="cornish_fisher",
	)
	_, exkurt = _std_moments(out["F"], 100.0)
	assert exkurt > 1.5                           # fat tails recovered from scenarios


def test_higher_moments_matches_skew_sign():
	out = simulate.simulate_terminal_prices(
		[_skewed_spec()], TODAY, 365, np.eye(1), n_paths=80_000, seed=7,
		distribution="cornish_fisher",
	)
	skew, _ = _std_moments(out["S"], 100.0)
	assert skew > 0.3                             # positive skew preserved


def test_johnson_matches_moments_exactly():
	# Same fat-tail view, Johnson transform: kurtosis AND skew should land on
	# the scenario moments (CF only gets part way for hard shapes).
	out = simulate.simulate_terminal_prices(
		[_fat_tail_spec()], TODAY, 365, np.eye(1), n_paths=300_000, seed=7,
		distribution="johnson",
	)
	skew, exkurt = _std_moments(out["F"], 100.0)
	from kellyfolio.core.simulate import _moments_from_scenarios
	_, _, s_target, k_target = _moments_from_scenarios(
		_fat_tail_spec().view.scenarios, 100.0,
	)
	assert abs(skew - s_target) < 0.15
	# Sample kurtosis of a heavy-tailed marginal is noisy even at 300k paths;
	# exactness of the transform itself is asserted in test_shape.py.
	assert abs(exkurt - k_target) < 0.3 * k_target


def test_unknown_distribution_rejected():
	with pytest.raises(ValueError, match="unknown distribution"):
		simulate.simulate_terminal_prices(
			[_fat_tail_spec()], TODAY, 365, np.eye(1), n_paths=100,
			distribution="cauchy",
		)


def test_unknown_shape_scaling_rejected():
	with pytest.raises(ValueError, match="unknown shape_scaling"):
		simulate.simulate_terminal_prices(
			[_fat_tail_spec()], TODAY, 365, np.eye(1), n_paths=100,
			shape_scaling="sqrt",
		)


def test_cornish_fisher_guard_keeps_warp_monotone():
	from kellyfolio.core import shape

	# s=1.0,k=0.0 and the typical thin-tail s=0,k=-1 are NON-monotone combos.
	assert shape.cf_is_monotone(1.0, 0.0) is False
	assert shape.cf_is_monotone(0.0, -1.0) is False
	assert shape.cf_is_monotone(0.0, 6.0) is True   # fat tails are fine

	rng = np.random.default_rng(0)
	z = rng.standard_normal(20_000)
	order = np.argsort(z)
	# Whatever the requested moments, the warped marginal must stay a monotone
	# (rank-preserving) transform of z — never a folded tail.
	for s, k in [(1.0, 0.0), (0.0, -1.0), (0.9, -0.9), (0.6, 4.0), (-0.7, 2.0)]:
		out = shape.cf_warp(z, s, k)
		assert np.all(np.diff(out[order]) >= -1e-9), f"folded for s={s}, k={k}"


# --- shape scaling across horizons -------------------------------------------


def test_cumulant_scaling_of_continuous_moments():
	# i.i.d.-increment scaling: skew × 1/√s, exkurt × 1/s with s = T/T_view.
	# μ_T/σ_T are untouched.
	spec = _fat_tail_spec()
	mu0, s0, sk0, k0, _ = simulate._continuous_moments(
		spec, TODAY, 60, 252, shape_scaling="none",
	)
	mu1, s1, sk1, k1, _ = simulate._continuous_moments(
		spec, TODAY, 60, 252, shape_scaling="cumulant",
	)
	scale = 60 / 365
	assert (mu1, s1) == (mu0, s0)
	assert sk1 == pytest.approx(sk0 / math.sqrt(scale))
	assert k1 == pytest.approx(k0 / scale)


def test_cumulant_scaling_amplifies_sampled_tails_at_short_horizon():
	# At a 60d window on a 365d view, cumulant scaling multiplies exkurt ~6x;
	# the sampled marginal must be visibly fatter-tailed than the unscaled one.
	spec = _fat_tail_spec()
	base = simulate.simulate_terminal_prices(
		[spec], TODAY, 60, np.eye(1), n_paths=200_000, seed=3,
		distribution="johnson", shape_scaling="none",
	)
	scaled = simulate.simulate_terminal_prices(
		[spec], TODAY, 60, np.eye(1), n_paths=200_000, seed=3,
		distribution="johnson", shape_scaling="cumulant",
	)
	_, k_base = _std_moments(base["F"], 100.0)
	_, k_scaled = _std_moments(scaled["F"], 100.0)
	assert k_scaled > k_base + 2.0


# --- moment scaling to the rebalance horizon ----------------------------------


def test_continuous_terminal_mean_matches_scaled_mu():
	spec = _continuous_spec()
	# μ_view at 1y = 0.5 · ln(1.2) + 0.5 · ln(1.0) ≈ 0.0912
	# μ at 60d = μ_view · 60/365 ≈ 0.01499
	out = simulate.simulate_terminal_prices(
		[spec], TODAY, horizon_days=60, corr_matrix=np.eye(1),
		n_paths=50_000, seed=42,
	)
	mu_observed = float(np.mean(np.log(out["X"] / 100)))
	expected_mu = 0.5 * math.log(1.2) * 60 / 365
	assert mu_observed == pytest.approx(expected_mu, abs=0.005)


def test_continuous_terminal_sigma_matches_scaled():
	# σ_view = sqrt(0.5 · (ln(1.2)-μ)² + 0.5 · (0-μ)²) where μ = 0.5·ln(1.2)
	# σ_T = σ_view · sqrt(60/365)
	spec = _continuous_spec()
	out = simulate.simulate_terminal_prices(
		[spec], TODAY, 60, np.eye(1), n_paths=50_000, seed=42,
	)
	mu_view = 0.5 * math.log(1.2)
	var_view = 0.5 * (math.log(1.2) - mu_view) ** 2 + 0.5 * (0 - mu_view) ** 2
	sigma_T_expected = math.sqrt(var_view) * math.sqrt(60 / 365)
	sigma_observed = float(np.std(np.log(out["X"] / 100)))
	assert sigma_observed == pytest.approx(sigma_T_expected, rel=0.05)


def test_continuous_view_horizon_in_past_raises():
	view = Underlying(
		ticker="X", view_type="continuous",
		view_horizon=TODAY - timedelta(days=1),
		scenarios=[Scenario(p=0.5, price=110), Scenario(p=0.5, price=90)],
	)
	spec = SimSpec(ticker="X", spot=100, view=view, sigma_passive_annual=0.20)
	with pytest.raises(ValueError, match="view_horizon must be after"):
		simulate.simulate_terminal_prices([spec], TODAY, 60, np.eye(1), n_paths=10)


# --- correlation across assets ----------------------------------------------


def test_correlated_returns_match_input_correlation():
	# Two assets with input correlation 0.8.
	spec_a = _continuous_spec(ticker="A")
	spec_b = _continuous_spec(ticker="B")
	corr = np.array([[1.0, 0.8], [0.8, 1.0]])
	out = simulate.simulate_terminal_prices(
		[spec_a, spec_b], TODAY, 60, corr, n_paths=50_000, seed=42,
	)
	log_a = np.log(out["A"] / 100)
	log_b = np.log(out["B"] / 100)
	rho = float(np.corrcoef(log_a, log_b)[0, 1])
	assert rho == pytest.approx(0.8, abs=0.05)


def test_reproducible_with_seed():
	spec = _continuous_spec()
	a = simulate.simulate_terminal_prices([spec], TODAY, 60, np.eye(1), n_paths=1000, seed=42)
	b = simulate.simulate_terminal_prices([spec], TODAY, 60, np.eye(1), n_paths=1000, seed=42)
	assert np.array_equal(a["X"], b["X"])


def test_different_seeds_give_different_paths():
	spec = _continuous_spec()
	a = simulate.simulate_terminal_prices([spec], TODAY, 60, np.eye(1), n_paths=1000, seed=1)
	b = simulate.simulate_terminal_prices([spec], TODAY, 60, np.eye(1), n_paths=1000, seed=2)
	assert not np.array_equal(a["X"], b["X"])


# --- event view -------------------------------------------------------------


def test_event_in_window_uses_discrete_distribution():
	# Single event with scenarios that determine terminal price exactly.
	event_date = TODAY + timedelta(days=30)
	view = Underlying(
		ticker="X", view_type="event",
		view_horizon=event_date,
		scenarios=[
			Scenario(name="beat", p=0.6, price=150.0),
			Scenario(name="miss", p=0.4, price=70.0),
		],
	)
	spec = SimSpec(ticker="X", spot=100, view=view, sigma_passive_annual=0.20)
	out = simulate.simulate_terminal_prices(
		[spec], TODAY, 60, np.eye(1), n_paths=50_000, seed=42,
	)
	# Mean of *prices* should approach the probability-weighted scenario mean.
	expected = 0.6 * 150 + 0.4 * 70
	assert float(np.mean(out["X"])) == pytest.approx(expected, rel=0.02)


def test_event_outside_window_uses_passive_drift():
	# Event far in future → during [0, T_rebal] only passive σ walk happens.
	view = Underlying(
		ticker="X", view_type="event",
		view_horizon=TODAY + timedelta(days=400),
		scenarios=[Scenario(p=0.5, price=200.0), Scenario(p=0.5, price=50.0)],
	)
	spec = SimSpec(ticker="X", spot=100, view=view, sigma_passive_annual=0.20)
	out = simulate.simulate_terminal_prices(
		[spec], TODAY, 60, np.eye(1), n_paths=50_000, seed=42,
	)
	# Without an in-window event, terminal prices should stay near spot.
	assert float(np.mean(out["X"])) == pytest.approx(100, rel=0.02)


# --- composite view ---------------------------------------------------------


def test_composite_log_returns_include_jensen_bias_from_symmetric_shocks():
	# Continuous baseline: spot=100, scenarios both at 100 → μ=0, σ=0.
	# Event in window with symmetric pct shocks ±10%, p=0.5 each.
	# log1p mean: 0.5·ln(1.1) + 0.5·ln(0.9) ≈ −0.00503 (Jensen).
	continuous = ContinuousView(
		view_horizon=TODAY + timedelta(days=365),
		scenarios=[Scenario(p=0.5, price=100), Scenario(p=0.5, price=100)],
	)
	event = Event(
		name="earnings", date=TODAY + timedelta(days=30),
		scenarios=[EventShock(p=0.5, shock_pct=10.0), EventShock(p=0.5, shock_pct=-10.0)],
	)
	view = Underlying(
		ticker="X", view_type="composite",
		continuous=continuous, events=[event],
	)
	spec = SimSpec(ticker="X", spot=100, view=view, sigma_passive_annual=0.10)
	out = simulate.simulate_terminal_prices(
		[spec], TODAY, 60, np.eye(1), n_paths=50_000, seed=42,
	)
	mu_observed = float(np.mean(np.log(out["X"] / 100)))
	expected = 0.5 * math.log(1.1) + 0.5 * math.log(0.9)
	assert mu_observed == pytest.approx(expected, abs=0.003)


def test_composite_outside_window_events_ignored():
	continuous = ContinuousView(
		view_horizon=TODAY + timedelta(days=365),
		scenarios=[Scenario(p=0.5, price=100), Scenario(p=0.5, price=100)],
	)
	# Event date is after T_rebal — should NOT shift the mean.
	event = Event(
		name="far_event", date=TODAY + timedelta(days=120),
		scenarios=[EventShock(p=1.0, shock_pct=50.0)],
	)
	view = Underlying(
		ticker="X", view_type="composite",
		continuous=continuous, events=[event],
	)
	spec = SimSpec(ticker="X", spot=100, view=view, sigma_passive_annual=0.10)
	out = simulate.simulate_terminal_prices(
		[spec], TODAY, 60, np.eye(1), n_paths=20_000, seed=42,
	)
	# Without the event, baseline scenarios are both 100 — only passive σ walk.
	assert float(np.mean(out["X"])) == pytest.approx(100, rel=0.01)


# --- edge cases -------------------------------------------------------------


def test_empty_specs_returns_empty():
	out = simulate.simulate_terminal_prices(
		[], TODAY, 60, np.zeros((0, 0)), n_paths=100, seed=42,
	)
	assert out == {}


def test_single_asset_avoids_cholesky():
	# n=1 path should not crash on the Cholesky decomposition.
	spec = _continuous_spec()
	out = simulate.simulate_terminal_prices(
		[spec], TODAY, 60, np.array([[1.0]]), n_paths=100, seed=42,
	)
	assert out["X"].shape == (100,)


def test_passive_only_when_view_is_none():
	# No view → μ=0, σ=σ_passive_T. Mean log-return ≈ 0.
	spec = SimSpec(ticker="X", spot=100, view=None, sigma_passive_annual=0.20)
	out = simulate.simulate_terminal_prices(
		[spec], TODAY, 60, np.eye(1), n_paths=50_000, seed=42,
	)
	mu = float(np.mean(np.log(out["X"] / 100)))
	assert abs(mu) < 0.01


def test_passive_sigma_scales_by_calendar_days():
	# Passive σ over the horizon must be σ_annual·√(horizon_days/365) — calendar
	# days, NOT trading days (trading-day scaling would overstate it ~20%).
	spec = SimSpec(ticker="X", spot=100, view=None, sigma_passive_annual=0.40)
	out = simulate.simulate_terminal_prices(
		[spec], TODAY, horizon_days=90, corr_matrix=np.eye(1),
		n_paths=200_000, seed=11,
	)
	realized = float(np.std(np.log(out["X"] / 100)))
	expected = 0.40 * math.sqrt(90 / 365)
	assert realized == pytest.approx(expected, rel=0.02)
