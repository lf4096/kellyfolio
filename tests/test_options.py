"""Black-Scholes pricing, Greeks, and IV inversion."""

import math

import numpy as np
import pytest

from kellyfolio.core import options


# --- BS price ---------------------------------------------------------------


def test_bs_atm_call_hull_reference():
	# Hull's textbook standard: S=K=100, T=1, σ=20%, r=5% → ~10.4506
	price = options.bs_price(100.0, 100.0, 1.0, 0.20, 0.05, "C")
	assert price == pytest.approx(10.4506, abs=1e-3)


def test_bs_atm_put_hull_reference():
	price = options.bs_price(100.0, 100.0, 1.0, 0.20, 0.05, "P")
	# From put-call parity: P = C - S + K·exp(-rT) = 10.4506 - 100 + 95.123 ≈ 5.5735
	assert price == pytest.approx(5.5735, abs=1e-3)


def test_put_call_parity():
	S, K, T, sigma, r = 110.0, 100.0, 0.5, 0.30, 0.04
	c = options.bs_price(S, K, T, sigma, r, "C")
	p = options.bs_price(S, K, T, sigma, r, "P")
	# C - P = S - K·exp(-rT)
	expected = S - K * math.exp(-r * T)
	assert (c - p) == pytest.approx(expected, abs=1e-6)


def test_bs_zero_time_returns_intrinsic():
	assert options.bs_price(120.0, 100.0, 0.0, 0.20, 0.05, "C") == 20.0
	assert options.bs_price(80.0, 100.0, 0.0, 0.20, 0.05, "C") == 0.0
	assert options.bs_price(80.0, 100.0, 0.0, 0.20, 0.05, "P") == 20.0


def test_bs_zero_vol_returns_intrinsic():
	# σ=0 with positive T still returns intrinsic per the early-out branch.
	assert options.bs_price(120.0, 100.0, 1.0, 0.0, 0.05, "C") == 20.0


def test_bs_vectorized_spot_monotone_in_S():
	prices = options.bs_price(np.array([90.0, 100.0, 110.0]), 100.0, 1.0, 0.20, 0.05, "C")
	assert prices.shape == (3,)
	assert prices[0] < prices[1] < prices[2]


def test_bs_deep_otm_call_near_zero():
	price = options.bs_price(50.0, 200.0, 0.5, 0.20, 0.05, "C")
	assert price < 1e-3


# --- Greeks -----------------------------------------------------------------


def test_greeks_atm_call_basic_signs():
	g = options.bs_greeks(100.0, 100.0, 1.0, 0.20, 0.05, "C")
	# ATM call delta sits slightly above 0.5 with positive r.
	assert 0.55 < g.delta < 0.70
	assert g.gamma > 0
	assert g.vega > 0


def test_put_call_delta_parity():
	# delta_call - delta_put = 1 for European options.
	gc = options.bs_greeks(110.0, 100.0, 0.5, 0.30, 0.04, "C")
	gp = options.bs_greeks(110.0, 100.0, 0.5, 0.30, 0.04, "P")
	assert (gc.delta - gp.delta) == pytest.approx(1.0, abs=1e-6)
	assert gc.gamma == pytest.approx(gp.gamma, abs=1e-6)
	assert gc.vega == pytest.approx(gp.vega, abs=1e-6)


def test_greeks_deep_itm_call_delta_near_one():
	g = options.bs_greeks(200.0, 100.0, 1.0, 0.20, 0.05, "C")
	assert g.delta > 0.95


def test_greeks_deep_otm_call_delta_near_zero():
	g = options.bs_greeks(50.0, 100.0, 1.0, 0.20, 0.05, "C")
	assert g.delta < 0.05


def test_greeks_degenerate_branch_at_expiry():
	# t=0 and σ=0 should return the degenerate moneyness-based delta.
	g_itm = options.bs_greeks(120.0, 100.0, 0.0, 0.20, 0.05, "C")
	g_otm = options.bs_greeks(80.0, 100.0, 0.0, 0.20, 0.05, "C")
	g_itm_put = options.bs_greeks(80.0, 100.0, 0.0, 0.20, 0.05, "P")
	assert g_itm.delta == 1.0 and g_itm.gamma == 0 and g_itm.vega == 0
	assert g_otm.delta == 0.0
	assert g_itm_put.delta == -1.0


# --- Implied volatility -----------------------------------------------------


def test_iv_round_trip_recovers_input_sigma():
	sigma_true = 0.40
	price = options.bs_price(110.0, 100.0, 0.5, sigma_true, 0.04, "C")
	solved = options.implied_vol(price, 110.0, 100.0, 0.5, 0.04, "C")
	assert solved == pytest.approx(sigma_true, abs=1e-4)


def test_iv_put_round_trip():
	sigma_true = 0.55
	price = options.bs_price(90.0, 100.0, 0.25, sigma_true, 0.03, "P")
	solved = options.implied_vol(price, 90.0, 100.0, 0.25, 0.03, "P")
	assert solved == pytest.approx(sigma_true, abs=1e-4)


def test_iv_below_intrinsic_lower_bound_returns_nan():
	# For a call: lower bound is S - K·exp(-rT). Mark below that violates no-arb.
	S, K, T, r = 100.0, 50.0, 1.0, 0.05
	lower = S - K * math.exp(-r * T)
	# Mark well below the no-arb floor.
	iv = options.implied_vol(lower - 5.0, S, K, T, r, "C")
	assert math.isnan(iv)


def test_iv_above_spot_upper_bound_returns_nan():
	# For a call: upper bound is S. Mark > S violates no-arb.
	iv = options.implied_vol(150.0, 100.0, 50.0, 1.0, 0.05, "C")
	assert math.isnan(iv)


def test_iv_at_t_zero_returns_nan():
	iv = options.implied_vol(10.0, 110.0, 100.0, 0.0, 0.05, "C")
	assert math.isnan(iv)


def test_iv_zero_price_returns_nan():
	iv = options.implied_vol(0.0, 100.0, 100.0, 1.0, 0.05, "C")
	assert math.isnan(iv)


def test_iv_at_intrinsic_returns_floor_not_nan():
	# Deep-ITM call where market price equals the no-arb intrinsic floor:
	# σ→0 is the right answer (delta-1 forward), not NaN. Otherwise the
	# position would be silently dropped from the optimization.
	S, K, T, r = 200.0, 50.0, 0.5, 0.04
	lower = S - K * math.exp(-r * T)
	iv = options.implied_vol(lower, S, K, T, r, "C")
	assert not math.isnan(iv)
	assert iv == pytest.approx(1e-4, abs=1e-6)
