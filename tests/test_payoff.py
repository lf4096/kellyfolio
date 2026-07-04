"""IV reverse-solve and per-position returns matrix."""

from datetime import timedelta

import numpy as np
import pytest

from kellyfolio.core import options, payoff
from kellyfolio.core.payoff import OptionInfo
from tests.conftest import TODAY, make_option, make_stock


# --- derive_implied_vols ----------------------------------------------------


def test_derive_iv_round_trip():
	# Generate a market price with known σ, then reverse-solve from the position.
	sigma_true = 0.40
	S, K, r = 110.0, 100.0, 0.04
	expiry = TODAY + timedelta(days=183)  # ~0.5y
	t_yrs = (expiry - TODAY).days / 365.0
	price = float(options.bs_price(S, K, t_yrs, sigma_true, r, "C"))

	pos = make_option(
		underlying="X", strike=K, expiration=expiry,
		option_type="C", current_price=price,
	)
	out = payoff.derive_implied_vols([pos], {"X": S}, TODAY, r)
	assert pos.id in out
	info = out[pos.id]
	assert info.implied_vol == pytest.approx(sigma_true, abs=1e-3)
	# Delta of an ITM call should be in (0.5, 1.0).
	assert 0.5 < info.delta < 1.0


def test_derive_iv_skips_options_below_lower_bound():
	# Mark below intrinsic — IV solver returns NaN, payoff drops the entry.
	pos = make_option(
		underlying="X", strike=100, expiration=TODAY + timedelta(days=365),
		option_type="C", current_price=1.0,
	)
	out = payoff.derive_implied_vols([pos], {"X": 200}, TODAY, 0.04)
	assert pos.id not in out


def test_derive_iv_ignores_stock_positions():
	stock = make_stock(ticker="GOOG", current_price=100)
	out = payoff.derive_implied_vols([stock], {"GOOG": 100}, TODAY, 0.04)
	assert out == {}


def test_derive_iv_skips_when_spot_missing():
	pos = make_option(underlying="UNKNOWN", current_price=10.0)
	out = payoff.derive_implied_vols([pos], {}, TODAY, 0.04)
	assert pos.id not in out


def test_derive_iv_skips_expired_option():
	# t_yrs <= 0 → skipped entirely.
	pos = make_option(
		underlying="X", strike=100, expiration=TODAY,
		option_type="C", current_price=10.0,
	)
	out = payoff.derive_implied_vols([pos], {"X": 110}, TODAY, 0.04)
	assert pos.id not in out


# --- returns_matrix: stocks -------------------------------------------------


def test_stock_returns_simple_formula():
	pos = make_stock(ticker="X", current_price=100)
	terminal = {"X": np.array([110.0, 90.0, 100.0])}
	R = payoff.returns_matrix([pos], terminal, {}, TODAY, 60, 0.04)
	assert R.shape == (3, 1)
	assert R[0, 0] == pytest.approx(0.10)
	assert R[1, 0] == pytest.approx(-0.10)
	assert R[2, 0] == pytest.approx(0.0)


def test_stock_with_missing_terminal_prices_is_zero():
	pos = make_stock(ticker="X", current_price=100)
	# Terminal has prices for a different ticker; position's column stays 0.
	terminal = {"OTHER": np.array([110.0, 90.0])}
	R = payoff.returns_matrix([pos], terminal, {}, TODAY, 60, 0.04)
	assert R.shape == (2, 1)
	assert np.all(R == 0)


def test_stock_with_zero_current_price_is_zero_column():
	pos = make_stock(ticker="X", current_price=0)
	terminal = {"X": np.array([110.0, 90.0])}
	R = payoff.returns_matrix([pos], terminal, {}, TODAY, 60, 0.04)
	assert np.all(R == 0)


# --- returns_matrix: options ------------------------------------------------


def test_option_returns_from_bs_repricing():
	# Build an option, simulate two terminal prices, expect BS-implied returns.
	S0, K, r, sigma = 100.0, 100.0, 0.04, 0.30
	expiry = TODAY + timedelta(days=365)
	t_yrs_now = (expiry - TODAY).days / 365.0
	current_price = float(options.bs_price(S0, K, t_yrs_now, sigma, r, "C"))

	pos = make_option(
		underlying="X", strike=K, expiration=expiry,
		current_price=current_price,
	)
	info = {pos.id: OptionInfo(implied_vol=sigma, delta=0.5, gamma=0.0, vega=0.0)}
	terminal = {"X": np.array([110.0, 90.0])}

	R = payoff.returns_matrix([pos], terminal, info, TODAY, horizon_days=60, risk_free=r)
	# t_remaining = (365 − 60)/365 ≈ 0.836
	t_remaining = max(t_yrs_now - 60 / 365, 0.0)
	expected_v_up = float(options.bs_price(110.0, K, t_remaining, sigma, r, "C"))
	expected_v_dn = float(options.bs_price(90.0, K, t_remaining, sigma, r, "C"))
	assert R[0, 0] == pytest.approx(expected_v_up / current_price - 1, abs=1e-9)
	assert R[1, 0] == pytest.approx(expected_v_dn / current_price - 1, abs=1e-9)


def test_option_without_iv_info_column_is_zero():
	pos = make_option(underlying="X", current_price=10.0)
	# option_info is empty → early-continue → zeros.
	terminal = {"X": np.array([110.0, 90.0])}
	R = payoff.returns_matrix([pos], terminal, {}, TODAY, 60, 0.04)
	assert np.all(R == 0)


def test_option_expiring_during_window_uses_intrinsic():
	# expiry = T_rebal → t_remaining = 0 → BS returns intrinsic at S_T.
	expiry = TODAY + timedelta(days=60)
	K = 100.0
	current_price = 5.0
	pos = make_option(
		underlying="X", strike=K, expiration=expiry,
		current_price=current_price,
	)
	info = {pos.id: OptionInfo(implied_vol=0.30, delta=0.5, gamma=0.0, vega=0.0)}
	terminal = {"X": np.array([120.0, 80.0])}

	R = payoff.returns_matrix([pos], terminal, info, TODAY, horizon_days=60, risk_free=0.04)
	# t_remaining = 0 → BS returns intrinsic.
	# Call payoff at expiry: max(S_T - K, 0). r = V_T / V_0 - 1.
	assert R[0, 0] == pytest.approx(20.0 / current_price - 1)
	assert R[1, 0] == pytest.approx(0.0 / current_price - 1)


def test_empty_inputs_return_zero_matrix():
	assert payoff.returns_matrix([], {}, {}, TODAY, 60, 0.04).shape == (0, 0)
	# Empty terminal_prices → (0, len(positions)).
	pos = make_stock(ticker="X")
	assert payoff.returns_matrix([pos], {}, {}, TODAY, 60, 0.04).shape == (0, 1)
