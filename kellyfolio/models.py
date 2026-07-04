"""Pydantic domain models.

Two domains live here:

* ``views.yaml`` — user-maintained: global config, subjective scenarios per
  underlying, and correlation overrides.
* Loaded account state — parsed from broker snapshots: positions, cash,
  total NAV in the base currency.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


# --- views.yaml -------------------------------------------------------------


class Scenario(BaseModel):
	"""A single price-probability point at a horizon date."""

	name: str | None = None
	p: float = Field(gt=0, le=1)
	price: float = Field(gt=0)


class ContinuousView(BaseModel):
	view_horizon: date
	scenarios: list[Scenario]

	@model_validator(mode="after")
	def _normalize(self) -> "ContinuousView":
		_require_probs(self.scenarios)
		return self


class EventShock(BaseModel):
	name: str | None = None
	p: float = Field(gt=0, le=1)
	shock_pct: float


class Event(BaseModel):
	name: str
	date: date
	scenarios: list[EventShock]

	@model_validator(mode="after")
	def _normalize(self) -> "Event":
		_require_probs(self.scenarios)
		return self


class Underlying(BaseModel):
	"""A user's view on a single underlying ticker."""

	model_config = ConfigDict(extra="forbid")

	ticker: str
	view_type: Literal["continuous", "event", "composite"] = "continuous"
	view_horizon: date | None = None
	scenarios: list[Scenario] | None = None
	continuous: ContinuousView | None = None
	events: list[Event] | None = None

	# Auto-filled by `portfolio init`; not required for math but kept for display.
	current_price: float | None = None
	exchange: str | None = None
	currency: str | None = None
	notes: str | None = None

	@model_validator(mode="after")
	def _shape_by_type(self) -> "Underlying":
		if self.view_type == "continuous":
			if not (self.view_horizon and self.scenarios):
				raise ValueError(
					f"{self.ticker}: continuous view needs view_horizon and scenarios"
				)
			_require_probs(self.scenarios)
		elif self.view_type == "event":
			if not (self.view_horizon and self.scenarios):
				raise ValueError(
					f"{self.ticker}: event view needs view_horizon and scenarios"
				)
			_require_probs(self.scenarios)
		elif self.view_type == "composite":
			if not (self.continuous and self.events):
				raise ValueError(
					f"{self.ticker}: composite view needs continuous and events"
				)
		return self


class CorrelationOverride(BaseModel):
	pair: tuple[str, str]
	rho: float = Field(ge=-1, le=1)

	@model_validator(mode="after")
	def _distinct_pair(self) -> "CorrelationOverride":
		# A self-pair would write rho onto the correlation-matrix diagonal,
		# silently rescaling that asset's variance (PSD repair sees it as valid).
		if self.pair[0] == self.pair[1]:
			raise ValueError(
				f"correlation override pair must be two different tickers, "
				f"got [{self.pair[0]}, {self.pair[1]}]"
			)
		return self


class GlobalConfig(BaseModel):
	risk_free: float = 0.045
	kelly_fraction: float = Field(default=0.4, gt=0, le=1)
	rebalance_horizon_days: int = Field(default=60, gt=0)
	max_leverage: float = Field(default=1.5, ge=0)
	max_position_weight: float = Field(default=0.25, gt=0, le=1)
	short_allowed: bool = False
	missing_view: Literal["error", "hold", "passive", "skip"] = "error"
	# Trading days per calendar year, used to annualize.
	trading_days_per_year: int = 252
	# History window used for the correlation matrix (calendar days).
	history_days: int = 180
	# Add a zero-position stock candidate for every underlying that has a view but
	# no held stock leg, so the optimizer can size it from flat — whether it is
	# currently held only via options or not held at all (e.g. a watchlist name
	# you have written a view for).
	synthetic_stock_for_views: bool = False
	# Match the skew AND kurtosis of each view's scenarios in the simulation
	# (Cornish-Fisher), not just mean/variance.
	# DEPRECATED in favor of view_distribution; kept for back-compat. None means
	# "not set" (so the modern default applies); an explicit false still forces
	# normal, an explicit true cornish_fisher.
	higher_moment_matching: bool | None = None
	# How continuous-view log-returns are sampled:
	#   normal         — Normal(μ, σ): two-moment lognormal prices.
	#   cornish_fisher — CF-warped normal; partial skew/kurt match (shrunk
	#                    to the expansion's validity region).
	#   johnson        — Johnson SU/SB transform; exact skew/kurt match over
	#                    the whole feasible moment plane (default; falls back
	#                    to CF with a warning on the rare unfittable shape).
	view_distribution: Literal["normal", "cornish_fisher", "johnson"] | None = None
	# How a view's skew/kurtosis transfer from the view horizon to the rebalance
	# horizon:
	#   none     — passed through unscaled (the view shape is taken literally
	#              at T_rebal; understates shape at shorter windows).
	#   cumulant — i.i.d.-increment scaling: with s = T_rebal/T_view, skew
	#              scales by 1/√s and excess kurtosis by 1/s (cumulants are
	#              linear in time), so shorter windows carry MORE shape.
	view_shape_scaling: Literal["none", "cumulant"] = "none"
	# Optional hard cap on each underlying's |delta-adjusted exposure| as a NAV
	# fraction: stock weight + Σ option_weight · Δ·S/price, summed over all legs
	# on the underlying. None disables. Complements max_position_weight, which
	# caps option legs only by premium weight — a weak bound on their true
	# notional exposure.
	max_underlying_exposure: float | None = Field(default=None, gt=0)

	def effective_distribution(self) -> Literal["normal", "cornish_fisher", "johnson"]:
		if self.view_distribution is not None:
			return self.view_distribution
		if self.higher_moment_matching is not None:
			return "cornish_fisher" if self.higher_moment_matching else "normal"
		return "johnson"


class ViewsFile(BaseModel):
	model_config = ConfigDict(extra="forbid")

	risk_free: float | None = None
	kelly_fraction: float | None = None
	rebalance_horizon_days: int | None = None
	max_leverage: float | None = None
	max_position_weight: float | None = None
	short_allowed: bool | None = None
	missing_view: Literal["error", "hold", "passive", "skip"] | None = None
	trading_days_per_year: int | None = None
	history_days: int | None = None
	synthetic_stock_for_views: bool | None = None
	higher_moment_matching: bool | None = None
	view_distribution: Literal["normal", "cornish_fisher", "johnson"] | None = None
	view_shape_scaling: Literal["none", "cumulant"] | None = None
	max_underlying_exposure: float | None = Field(default=None, gt=0)

	underlyings: list[Underlying] = []
	correlation_overrides: list[CorrelationOverride] = []

	def global_config(self) -> GlobalConfig:
		overrides = {
			k: v
			for k, v in self.model_dump().items()
			if k in GlobalConfig.model_fields and v is not None
		}
		return GlobalConfig(**overrides)


# --- Account / positions ----------------------------------------------------


class StockPosition(BaseModel):
	kind: Literal["stock"] = "stock"
	id: str
	underlying: str
	exchange: str
	currency: str
	fx_to_base: float
	qty: float
	current_price: float
	cost_basis: float
	side: Literal["Long", "Short"]
	value_local: float
	value_base: float


class OptionPosition(BaseModel):
	kind: Literal["option"] = "option"
	id: str
	underlying: str
	exchange: str
	currency: str
	fx_to_base: float
	option_type: Literal["C", "P"]
	strike: float
	expiration: date
	multiplier: float
	qty: float
	current_price: float
	cost_basis: float
	side: Literal["Long", "Short"]
	value_local: float
	value_base: float


Position = StockPosition | OptionPosition


class AccountSnapshot(BaseModel):
	"""Parsed and normalized view of one stored account snapshot."""

	as_of: date
	base_currency: str
	total_nav: float
	cash_base: float
	positions: list[Position]


# --- helpers ----------------------------------------------------------------


def _require_probs(items: list) -> None:
	"""Validate that probabilities sum to ~1.0, then renormalize in-place.

	Accepting a small slack (5%) lets users write nicer round numbers; the
	renormalization ensures downstream math sees a true probability mass
	function regardless — moment computation and the discrete samplers must
	agree on the weights.
	"""
	if not items:
		return
	total = sum(it.p for it in items)
	# 5% slack with a tiny epsilon: sums like 0.5+0.55 land at 1.0500000000000004
	# in float arithmetic and would otherwise miss the boundary on the strict >.
	if abs(total - 1.0) > 0.05 + 1e-9:
		names = ", ".join(getattr(it, "name", None) or "?" for it in items)
		raise ValueError(
			f"scenario probabilities sum to {total:.3f}, expected ~1.0 "
			f"(entries: {names})"
		)
	if abs(total - 1.0) > 1e-9:
		for it in items:
			it.p = it.p / total


def signed_weight(p: Position, nav: float) -> float:
	"""Signed NAV weight of a position.

	``side`` is the single source of truth for direction — ``value_base`` is
	stored unsigned by the account loader, so a Short position contributes a
	negative weight without double-flipping.
	"""
	sign = -1.0 if p.side == "Short" else 1.0
	return sign * p.value_base / nav
