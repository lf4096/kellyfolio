"""Pydantic validation and probability normalization."""

from datetime import date

import pytest
from pydantic import ValidationError

from kellyfolio.models import (
	ContinuousView,
	CorrelationOverride,
	Event,
	EventShock,
	GlobalConfig,
	Scenario,
	Underlying,
	ViewsFile,
)


# --- Scenario / EventShock primitives ---------------------------------------


def test_scenario_basic_valid():
	s = Scenario(p=0.5, price=100.0)
	assert s.p == 0.5


def test_scenario_zero_probability_rejected():
	with pytest.raises(ValidationError):
		Scenario(p=0.0, price=100.0)


def test_scenario_negative_price_rejected():
	with pytest.raises(ValidationError):
		Scenario(p=0.5, price=-1.0)


def test_event_shock_zero_probability_rejected():
	with pytest.raises(ValidationError):
		EventShock(p=0.0, shock_pct=10.0)


def test_event_shock_negative_shock_allowed():
	# shock_pct has no bound — drawdowns are valid scenarios.
	es = EventShock(p=0.5, shock_pct=-50.0)
	assert es.shock_pct == -50.0


# --- probability normalization ---------------------------------------------


def test_continuous_probs_normalize_in_place_within_slack():
	# Sum 1.05 — inside the 5% slack; should normalize.
	view = ContinuousView(
		view_horizon=date(2027, 1, 1),
		scenarios=[
			Scenario(p=0.5, price=100),
			Scenario(p=0.55, price=110),
		],
	)
	total = sum(s.p for s in view.scenarios)
	assert total == pytest.approx(1.0, abs=1e-9)
	assert view.scenarios[0].p == pytest.approx(0.5 / 1.05, abs=1e-9)


def test_continuous_probs_outside_slack_rejected():
	# Sum 0.6 — well outside the slack; should raise.
	with pytest.raises(ValidationError):
		ContinuousView(
			view_horizon=date(2027, 1, 1),
			scenarios=[Scenario(p=0.3, price=100), Scenario(p=0.3, price=110)],
		)


def test_event_probs_also_normalize():
	ev = Event(
		name="earnings",
		date=date(2026, 8, 20),
		scenarios=[EventShock(p=0.5, shock_pct=10.0), EventShock(p=0.55, shock_pct=-10.0)],
	)
	total = sum(s.p for s in ev.scenarios)
	assert total == pytest.approx(1.0, abs=1e-9)


# --- Underlying view shape validation --------------------------------------


def test_continuous_requires_horizon_and_scenarios():
	with pytest.raises(ValidationError):
		Underlying(ticker="X", view_type="continuous")


def test_event_requires_horizon_and_scenarios():
	with pytest.raises(ValidationError):
		Underlying(ticker="X", view_type="event")


def test_composite_requires_continuous_and_events():
	with pytest.raises(ValidationError):
		Underlying(ticker="X", view_type="composite")


def test_composite_well_formed():
	u = Underlying(
		ticker="ACME",
		view_type="composite",
		continuous=ContinuousView(
			view_horizon=date(2027, 6, 4),
			scenarios=[Scenario(p=0.6, price=600), Scenario(p=0.4, price=400)],
		),
		events=[
			Event(
				name="earnings",
				date=date(2026, 10, 22),
				scenarios=[EventShock(p=0.5, shock_pct=12.0), EventShock(p=0.5, shock_pct=-8.0)],
			),
		],
	)
	assert u.view_type == "composite"


def test_extra_field_on_underlying_rejected():
	with pytest.raises(ValidationError):
		Underlying(ticker="X", view_type="continuous", surprise_field=42)


# --- GlobalConfig boundaries ------------------------------------------------


def test_global_config_defaults_sane():
	cfg = GlobalConfig()
	assert cfg.kelly_fraction == 0.4
	assert cfg.max_leverage == 1.5
	assert cfg.rebalance_horizon_days == 60
	assert cfg.missing_view == "error"


def test_kelly_fraction_above_one_rejected():
	with pytest.raises(ValidationError):
		GlobalConfig(kelly_fraction=1.5)


def test_kelly_fraction_zero_rejected():
	with pytest.raises(ValidationError):
		GlobalConfig(kelly_fraction=0.0)


def test_max_position_weight_zero_rejected():
	with pytest.raises(ValidationError):
		GlobalConfig(max_position_weight=0.0)


def test_max_position_weight_above_one_rejected():
	with pytest.raises(ValidationError):
		GlobalConfig(max_position_weight=1.5)


def test_max_leverage_negative_rejected():
	with pytest.raises(ValidationError):
		GlobalConfig(max_leverage=-0.5)


def test_rebalance_horizon_zero_rejected():
	with pytest.raises(ValidationError):
		GlobalConfig(rebalance_horizon_days=0)


def test_max_underlying_exposure_must_be_positive():
	with pytest.raises(ValidationError):
		GlobalConfig(max_underlying_exposure=0.0)
	assert GlobalConfig(max_underlying_exposure=0.4).max_underlying_exposure == 0.4


# --- ViewsFile.global_config ------------------------------------------------


def test_views_file_global_config_uses_overrides():
	vf = ViewsFile(kelly_fraction=0.25, max_leverage=2.0)
	cfg = vf.global_config()
	assert cfg.kelly_fraction == 0.25
	assert cfg.max_leverage == 2.0
	# Untouched fields fall back to GlobalConfig defaults.
	assert cfg.rebalance_horizon_days == 60


def test_feature_flags_default_off_and_overridable():
	# higher_moment_matching defaults to None ("not set"), so the modern
	# view_distribution default can apply; an explicit value still wins.
	assert GlobalConfig().higher_moment_matching is None
	assert GlobalConfig().synthetic_stock_for_views is False
	assert GlobalConfig().view_shape_scaling == "none"
	assert GlobalConfig().max_underlying_exposure is None
	cfg = ViewsFile(higher_moment_matching=True, synthetic_stock_for_views=True).global_config()
	assert cfg.higher_moment_matching is True
	assert cfg.synthetic_stock_for_views is True


def test_correlation_override_rho_in_bounds():
	co = CorrelationOverride(pair=("A", "B"), rho=0.5)
	assert co.rho == 0.5
	with pytest.raises(ValidationError):
		CorrelationOverride(pair=("A", "B"), rho=1.5)
	with pytest.raises(ValidationError):
		CorrelationOverride(pair=("A", "B"), rho=-1.5)


def test_correlation_override_rejects_self_pair():
	# A self-pair would land rho on the correlation-matrix diagonal and silently
	# rescale that asset's variance — must be rejected at validation time.
	with pytest.raises(ValidationError, match="two different tickers"):
		CorrelationOverride(pair=("AAPL", "AAPL"), rho=0.5)
