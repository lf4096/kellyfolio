"""End-to-end engine orchestration: classification, optimization, edge cases.

The engine is wired through the ``StubProvider`` from conftest so tests stay
deterministic. Small ``n_paths`` for speed, but large enough to keep
Kelly-direction assertions stable.
"""

from datetime import timedelta

import numpy as np
import pytest

from kellyfolio import engine
from tests.conftest import (
	StubProvider,
	TODAY,
	make_account,
	make_continuous_view,
	make_history_with_drift,
	make_option,
	make_stock,
	make_views,
)


N_PATHS_FAST = 2000
SEED = 7


# --- helpers ----------------------------------------------------------------


def _run(account, views, *, history=None, spots=None, n_paths=N_PATHS_FAST):
	provider = StubProvider(history=history, spots=spots)
	return engine.run(account, views, provider, n_paths=n_paths, seed=SEED)


def _row(alloc, position_id):
	for r in alloc.rows:
		if r.id == position_id:
			return r
	pytest.fail(f"row {position_id!r} not found in allocation")


# --- happy path: single stock with bullish view -----------------------------


def test_single_stock_with_view_targets_position_cap_when_high_drift():
	# Strong positive view → unclipped Kelly far exceeds the per-position cap.
	# max_position_weight is a hard, reachable ceiling (not scaled by f), so the
	# target lands exactly on it.
	stock = make_stock("GOOG", qty=100, current_price=100, exchange="NASDAQ")
	account = make_account([stock], total_nav=10_000, cash_base=0)
	view = make_continuous_view("GOOG", spot_anchor=100, bull_pct=0.60, tail_pct=-0.05)
	views = make_views([view], missing_view="skip")
	history = make_history_with_drift(["GOOG"], days=180, daily_drift=0.002, daily_sigma=0.01)

	alloc = _run(account, views, history=history)
	row = _row(alloc, stock.id)

	assert row.mode == "optimize"
	assert row.target_weight == pytest.approx(views.max_position_weight, abs=5e-3)


def test_total_target_includes_cash_residual():
	stock = make_stock("GOOG", current_price=100, exchange="NASDAQ")
	account = make_account([stock], total_nav=10_000, cash_base=1_000)
	view = make_continuous_view("GOOG", spot_anchor=100)
	views = make_views([view], missing_view="skip")
	history = make_history_with_drift(["GOOG"])

	alloc = _run(account, views, history=history)
	total = sum(r.target_weight for r in alloc.rows)
	# Including the cash row, every dollar of NAV is allocated.
	assert total == pytest.approx(1.0, abs=1e-6)


# --- missing-view policies --------------------------------------------------


def test_missing_view_error_raises_missing_view_error():
	stock = make_stock("GOOG", current_price=100, exchange="NASDAQ")
	account = make_account([stock], total_nav=10_000)
	views = make_views([], missing_view="error")
	with pytest.raises(engine.MissingViewError) as exc:
		_run(account, views)
	assert "GOOG" in exc.value.missing


def test_missing_view_error_is_a_plain_exception():
	# Regression: the engine used to raise SystemExit here, which the web run
	# worker's `except Exception` cannot catch — leaving runs stuck "running"
	# forever. It must be an ordinary Exception so every caller can handle it.
	assert issubclass(engine.MissingViewError, Exception)
	assert not issubclass(engine.MissingViewError, SystemExit)


def test_missing_view_hold_pins_position_at_current_weight():
	stock = make_stock("GOOG", qty=100, current_price=100, exchange="NASDAQ")
	account = make_account([stock], total_nav=10_000, cash_base=0)
	views = make_views([], missing_view="hold")
	history = make_history_with_drift(["GOOG"])

	alloc = _run(account, views, history=history)
	row = _row(alloc, stock.id)
	assert row.mode == "hold"
	assert row.target_weight == pytest.approx(row.current_weight, abs=1e-9)


def test_missing_view_skip_keeps_position_at_current_in_report():
	stock = make_stock("GOOG", qty=100, current_price=100, exchange="NASDAQ")
	account = make_account([stock], total_nav=10_000, cash_base=0)
	views = make_views([], missing_view="skip")
	alloc = _run(account, views)
	row = _row(alloc, stock.id)
	assert row.mode == "skip"
	assert row.target_weight == row.current_weight


def test_missing_view_passive_lets_optimizer_resize():
	stock = make_stock("GOOG", qty=100, current_price=100, exchange="NASDAQ")
	account = make_account([stock], total_nav=10_000, cash_base=0)
	views = make_views([], missing_view="passive")
	history = make_history_with_drift(["GOOG"])

	alloc = _run(account, views, history=history)
	row = _row(alloc, stock.id)
	# Passive: μ=0 with positive σ and positive r_f → optimizer prefers cash.
	# Mode is still 'optimize' (not 'hold') because passive positions are
	# decision variables.
	assert row.mode == "optimize"
	assert row.target_weight == pytest.approx(0.0, abs=1e-3)


# --- leverage and per-position caps ----------------------------------------


def test_gross_leverage_cap_binds_with_multiple_high_drift_assets():
	# Several uncorrelated, strongly-bullish stocks. max_leverage is a hard
	# ceiling on the final gross, so the target gross stays at or below it.
	tickers = ["A", "B", "C", "D"]
	stocks = [make_stock(t, current_price=100, exchange="NASDAQ") for t in tickers]
	account = make_account(stocks, total_nav=100_000)
	view_lookup = {
		t: make_continuous_view(t, spot_anchor=100, bull_pct=0.50, tail_pct=-0.10)
		for t in tickers
	}
	views = make_views(list(view_lookup.values()))
	history = make_history_with_drift(tickers, daily_drift=0.0025, daily_sigma=0.012)

	alloc = _run(account, views, history=history)
	assert alloc.gross_leverage_target <= views.max_leverage + 1e-4


def test_held_position_consumes_gross_budget():
	# A held stock at 30% NAV is pinned and consumes gross budget; the active
	# stock is sized independently under the hard caps, then f-haircut.
	held = make_stock("HELD", qty=300, current_price=100, exchange="NASDAQ")  # value = 30k
	active = make_stock("ACT", qty=100, current_price=100, exchange="NASDAQ")  # value = 10k
	account = make_account([held, active], total_nav=100_000, cash_base=60_000)
	view = make_continuous_view("ACT", spot_anchor=100, bull_pct=0.50)
	views = make_views([view], missing_view="hold")
	history = make_history_with_drift(["HELD", "ACT"], daily_drift=0.002)

	alloc = _run(account, views, history=history)
	held_row = _row(alloc, held.id)
	active_row = _row(alloc, active.id)

	# Held stays pinned (never rescaled by the haircut).
	assert held_row.mode == "hold"
	assert held_row.target_weight == pytest.approx(0.30, abs=1e-6)
	# Active saturates the hard per-name ceiling (unaffected by f).
	assert active_row.target_weight == pytest.approx(
		views.max_position_weight, abs=5e-3,
	)


def test_held_gross_exceeds_max_leverage_keeps_active_at_zero():
	# Held position already at 200% NAV (e.g. extreme legacy book) already meets
	# the gross ceiling, leaving no room; the active stock target ends at 0.
	held = make_stock("LEGACY", qty=2_000, current_price=100, exchange="NASDAQ")  # 200k
	active = make_stock("ACT", qty=100, current_price=100, exchange="NASDAQ")
	account = make_account([held, active], total_nav=100_000)
	view = make_continuous_view("ACT", spot_anchor=100, bull_pct=0.80)
	views = make_views([view], missing_view="hold", max_leverage=1.5)
	history = make_history_with_drift(["LEGACY", "ACT"], daily_drift=0.002)

	alloc = _run(account, views, history=history)
	assert _row(alloc, active.id).target_weight == pytest.approx(0.0, abs=1e-6)


# --- per-underlying delta-adjusted exposure cap -------------------------------


def _stock_plus_call_setup():
	stock = make_stock("X", qty=100, current_price=100, exchange="NASDAQ")
	option = make_option(
		underlying="X", strike=100, expiration=TODAY + timedelta(days=400),
		option_type="C", current_price=12.0, qty=1,
	)
	account = make_account([stock, option], total_nav=100_000, cash_base=50_000)
	view = make_continuous_view("X", spot_anchor=100, bull_pct=0.60, tail_pct=-0.05)
	history = make_history_with_drift(["X"], daily_drift=0.002, daily_sigma=0.01)
	return account, view, history


def _delta_adjusted_exposure(alloc, stock_id, option_id, spot, option_price):
	srow = _row(alloc, stock_id)
	orow = _row(alloc, option_id)
	return srow.target_weight + orow.target_weight * orow.delta * spot / option_price


def test_max_underlying_exposure_caps_stock_plus_option():
	account, view, history = _stock_plus_call_setup()

	views = make_views([view])
	uncapped = _run(account, views, history=history, spots={"X": 100.0})
	exp_uncapped = _delta_adjusted_exposure(
		uncapped, "x_nasdaq", account.positions[1].id, 100.0, 12.0,
	)
	assert exp_uncapped > 0.5                       # without the cap, way beyond

	views = make_views([view])
	views.max_underlying_exposure = 0.30
	capped = _run(account, views, history=history, spots={"X": 100.0})
	exp_capped = _delta_adjusted_exposure(
		capped, "x_nasdaq", account.positions[1].id, 100.0, 12.0,
	)
	assert exp_capped <= 0.30 + 5e-3


def test_max_underlying_exposure_off_by_default():
	account, view, history = _stock_plus_call_setup()
	views = make_views([view])
	assert views.global_config().max_underlying_exposure is None


# --- IV failure path --------------------------------------------------------


def test_option_with_unsolvable_iv_is_skipped():
	# Mark below intrinsic = no-arb violation → IV solver returns NaN → engine
	# moves the position out of optimize/hold into skipped with a clear note.
	option = make_option(
		underlying="X", strike=50, expiration=TODAY + timedelta(days=365),
		option_type="C", current_price=1.0,
	)
	account = make_account([option], total_nav=100_000, cash_base=10_000)
	view = make_continuous_view("X", spot_anchor=200, bull_pct=0.30, tail_pct=-0.10)
	views = make_views([view])
	# History so correlation matrix is non-empty.
	history = make_history_with_drift(["X"])

	alloc = _run(account, views, history=history, spots={"X": 200.0})
	row = _row(alloc, option.id)
	assert row.mode == "skip"
	assert any("could not solve IV" in n for n in alloc.notes)


def test_skipped_positions_note_material_gross_exposure():
	# An unsolvable-IV option worth 2% NAV is moved to skipped: it stays at its
	# current weight but is invisible to max_leverage and the risk stats, so the
	# engine must call that out.
	option = make_option(
		underlying="X", strike=50, expiration=TODAY + timedelta(days=365),
		option_type="C", current_price=1.0, qty=20,     # value 2,000 = 2% NAV
	)
	account = make_account([option], total_nav=100_000, cash_base=10_000)
	view = make_continuous_view("X", spot_anchor=200, bull_pct=0.30, tail_pct=-0.10)
	views = make_views([view])
	history = make_history_with_drift(["X"])

	alloc = _run(account, views, history=history, spots={"X": 200.0})
	assert any("not counted against max_leverage" in n for n in alloc.notes)


# --- gradient sign check (proxy for r_f term correctness) -------------------


def test_zero_mark_stock_is_dropped_not_divided_by_zero():
	# A halted/delisted stock with a 0 broker mark used to reach log(price/spot)
	# and raise a bare ZeroDivisionError. The zero mark is now excluded from the
	# spot map, so the stock falls through the missing-spot path and is dropped
	# with a clear note instead of crashing.
	stock = make_stock("HALTED", qty=100, current_price=0.0, exchange="NASDAQ")
	account = make_account([stock], total_nav=10_000)
	view = make_continuous_view("HALTED", spot_anchor=100)
	views = make_views([view], missing_view="skip")
	from unittest import mock
	from kellyfolio.data.providers import YFinanceProvider
	with mock.patch.object(YFinanceProvider, "spot", return_value={}):
		alloc = _run(account, views, history=None, spots={})
	assert _row(alloc, stock.id).mode == "skip"
	assert any("could not fetch spot" in n for n in alloc.notes)


def test_zero_edge_asset_with_positive_rf_targets_cash():
	# A stock whose scenarios anchor at spot (μ ≈ 0) with positive σ should
	# prefer cash when r_f > 0. If the `-sign(w)·rf` term in the gradient had
	# the wrong sign, the optimizer would push weight up rather than down.
	stock = make_stock("FLAT", qty=100, current_price=100, exchange="NASDAQ")
	account = make_account([stock], total_nav=10_000, cash_base=0)
	# Symmetric scenarios → μ ≈ 0 in log-return space.
	view = make_continuous_view("FLAT", spot_anchor=100, bull_pct=0.10, tail_pct=-0.10)
	views = make_views([view], risk_free=0.05)
	history = make_history_with_drift(["FLAT"], daily_drift=0.0, daily_sigma=0.012)

	alloc = _run(account, views, history=history)
	row = _row(alloc, stock.id)
	# Direction of allocation, not the exact value: r_f makes cash preferable.
	assert row.target_weight < 0.05


# --- short stock end-to-end -------------------------------------------------


def test_short_stock_reports_negative_current_weight():
	# `models.signed_weight` is the single source of truth for sign. A Short
	# position shows up as a negative weight in the report.
	short = make_stock(
		"SHORTY", qty=-100, current_price=100, side="Short", exchange="NASDAQ",
	)
	account = make_account([short], total_nav=10_000, cash_base=10_000)
	views = make_views([], missing_view="hold")
	history = make_history_with_drift(["SHORTY"])

	alloc = _run(account, views, history=history)
	row = _row(alloc, short.id)
	assert row.current_weight < 0
	# Held → target equals current.
	assert row.target_weight == pytest.approx(row.current_weight, abs=1e-9)


# --- diagnostics: clamp warnings --------------------------------------------


def test_no_clamp_warning_under_modest_scenarios():
	# Standard setup shouldn't trip the bankruptcy clamp.
	stock = make_stock("GOOG", current_price=100, exchange="NASDAQ")
	account = make_account([stock], total_nav=10_000)
	view = make_continuous_view("GOOG", spot_anchor=100)
	views = make_views([view])
	history = make_history_with_drift(["GOOG"])

	alloc = _run(account, views, history=history)
	assert not any("clamped" in n for n in alloc.notes)


# --- spot fallback note -----------------------------------------------------


def test_missing_spot_for_option_drops_with_note():
	# Option on an underlying with no stock leg and no provider spot.
	option = make_option(
		underlying="UNKNOWN", strike=100,
		expiration=TODAY + timedelta(days=365), current_price=10.0,
	)
	account = make_account([option], total_nav=100_000)
	view = make_continuous_view("UNKNOWN", spot_anchor=110)
	# Mark current_price in the view as None so the engine has to ask the provider.
	view.current_price = None
	views = make_views([view])
	# StubProvider yields no spot → fetch_spots fallback also empty. To keep
	# this test offline, spots are empty on the stub AND yfinance is mocked out.
	from unittest import mock
	from kellyfolio.data.providers import YFinanceProvider
	with mock.patch.object(YFinanceProvider, "spot", return_value={}):
		alloc = _run(account, views, history=None, spots={})
	row = _row(alloc, option.id)
	# No spot → no IV → engine drops the option into skipped.
	assert row.mode == "skip"
	assert any("could not fetch spot" in n for n in alloc.notes)


# --- implied return (Black-Litterman reverse) -------------------------------


def test_implied_return_present_and_rises_with_current_weight():
	# The return implied by a position's current weight scales with that weight
	# (m_implied = r_f + (1/f)·Σ·w), so a bigger holding implies a bigger return.
	view = make_continuous_view("GOOG", spot_anchor=100)
	history = make_history_with_drift(["GOOG"])

	def implied(qty: float) -> float:
		stock = make_stock("GOOG", qty=qty, current_price=100, exchange="NASDAQ")
		account = make_account([stock], total_nav=100_000, cash_base=0)
		views = make_views([view], missing_view="skip")
		alloc = _run(account, views, history=history)
		return _row(alloc, stock.id).implied_return

	low = implied(100)   # 10% NAV
	high = implied(200)  # 20% NAV
	assert not np.isnan(low) and not np.isnan(high)
	assert high > low


# --- correlation conditioning diagnostic ------------------------------------


def test_corr_condition_single_asset_is_one():
	stock = make_stock("GOOG", current_price=100, exchange="NASDAQ")
	account = make_account([stock], total_nav=10_000)
	views = make_views([make_continuous_view("GOOG", spot_anchor=100)], missing_view="skip")
	history = make_history_with_drift(["GOOG"])

	alloc = _run(account, views, history=history)
	assert alloc.corr_condition == 1.0


def test_corr_condition_flags_collinear_override():
	from kellyfolio.models import CorrelationOverride

	stocks = [make_stock(t, current_price=100, exchange="NASDAQ") for t in ("A", "B")]
	account = make_account(stocks, total_nav=100_000)
	views = make_views([make_continuous_view(t, spot_anchor=100) for t in ("A", "B")])
	views.correlation_overrides = [CorrelationOverride(pair=("A", "B"), rho=0.999)]
	history = make_history_with_drift(["A", "B"])

	alloc = _run(account, views, history=history)
	assert alloc.corr_condition > 100
	assert any("ill-conditioned" in n for n in alloc.notes)


# --- synthetic flat stock for viewed underlyings ----------------------------


def _nvda_call_account():
	option = make_option(
		underlying="NVDA", strike=100, expiration=TODAY + timedelta(days=400),
		option_type="C", current_price=10.0,
	)
	account = make_account([option], total_nav=100_000, cash_base=10_000)
	view = make_continuous_view("NVDA", spot_anchor=100, bull_pct=0.5)
	view.current_price = 100.0
	return account, view


def test_synthetic_stock_for_option_only_name():
	account, view = _nvda_call_account()
	views = make_views([view], missing_view="skip")
	views.synthetic_stock_for_views = True
	history = make_history_with_drift(["NVDA"], daily_drift=0.002)

	alloc = _run(account, views, history=history, spots={"NVDA": 100.0})
	stk = _row(alloc, "nvda_stock")
	assert stk.kind == "stock"
	assert stk.current_weight == 0.0          # starts flat
	assert stk.target_weight > 0.0            # bullish view → optimizer buys the stock
	assert stk.target_qty > 0.0
	assert any("synthetic stock" in n for n in alloc.notes)


def test_synthetic_stock_for_unheld_viewed_name():
	# A view on a name not held at all (watchlist) -> flat buy candidate.
	held = make_stock("GOOG", qty=100, current_price=100, exchange="NASDAQ")
	account = make_account([held], total_nav=100_000, cash_base=10_000)
	goog_view = make_continuous_view("GOOG", spot_anchor=100)
	watch = make_continuous_view("WATCH", spot_anchor=50, bull_pct=0.5)
	watch.current_price = 50.0
	views = make_views([goog_view, watch], missing_view="skip")
	views.synthetic_stock_for_views = True
	history = make_history_with_drift(["GOOG", "WATCH"], daily_drift=0.002)

	alloc = _run(account, views, history=history, spots={"WATCH": 50.0})
	w = _row(alloc, "watch_stock")
	assert w.kind == "stock" and w.current_weight == 0.0
	assert w.target_weight > 0.0             # bullish view on an unheld name -> buy


def test_synthetic_stock_off_by_default():
	account, view = _nvda_call_account()
	views = make_views([view], missing_view="skip")  # flag defaults off
	history = make_history_with_drift(["NVDA"])

	alloc = _run(account, views, history=history, spots={"NVDA": 100.0})
	assert "nvda_stock" not in {r.id for r in alloc.rows}


# --- higher-moment matching flows through the engine ------------------------


def test_higher_moment_matching_changes_tail_risk():
	# Toggling the legacy flag must reach the simulator and change the portfolio
	# tail (proves the cfg flag is wired end-to-end). Concentrated center +
	# asymmetric small-prob tails → positive (fat) kurtosis AND skew → a valid
	# (monotone) Cornish-Fisher warp, so the flag genuinely changes the
	# distribution.
	from kellyfolio.models import Scenario, Underlying

	stock = make_stock("X", qty=250, current_price=100, exchange="NASDAQ")  # 25% NAV
	account = make_account([stock], total_nav=100_000, cash_base=0)
	view = Underlying(
		ticker="X", view_type="continuous", view_horizon=TODAY + timedelta(days=365),
		scenarios=[
			Scenario(p=0.75, price=108.0),   # bullish heavy center -> stock earns weight
			Scenario(p=0.10, price=200.0),   # small-prob far up -> fat right tail + skew
			Scenario(p=0.15, price=70.0),
		],
	)
	history = make_history_with_drift(["X"])

	def var5(flag: bool) -> float:
		views = make_views([view], missing_view="skip")
		views.higher_moment_matching = flag
		return _run(account, views, history=history).port_var_5

	assert abs(var5(True) - var5(False)) > 1e-3
