"""Per-underlying derivation of (μ, σ) from a view — mirrors `portfolio explain`.

The math intentionally duplicates ``simulate._moments_from_scenarios`` so the
response can carry every intermediate (per-scenario log-return, raw
view-horizon moments, time-scaled rebalance moments). The simulator helper
returns only the final pair.
"""

from __future__ import annotations

import math
from datetime import date as _date
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from kellyfolio.data import accounts
from kellyfolio.data import views as views_store
from kellyfolio.models import (
	Event,
	OptionPosition,
	Position,
	Scenario,
	StockPosition,
	Underlying,
)

router = APIRouter(tags=["explain"])


class ScenarioStep(BaseModel):
	name: str | None = None
	p: float
	price: float
	log_return: float


class EventStep(BaseModel):
	name: str | None = None
	p: float
	shock_pct: float
	log_return: float


class ContinuousExplain(BaseModel):
	view_horizon: _date
	view_days: int
	scenarios: list[ScenarioStep]
	mu_view: float
	sigma_view: float
	mu_rebal: float
	sigma_rebal: float


class EventExplain(BaseModel):
	name: str
	date: _date
	in_window: bool
	days_to_event: int
	scenarios: list[EventStep]
	mu_event: float
	sigma_event: float


class PositionLine(BaseModel):
	id: str
	kind: Literal["stock", "option"]
	description: str
	value_base: float
	nav_pct: float


class ExplainResponse(BaseModel):
	ticker: str
	as_of: _date
	rebalance_horizon_days: int
	spot: float | None
	spot_source: Literal["stock_position", "view", "unavailable"]
	view_type: Literal["continuous", "event", "composite"] | None
	continuous: ContinuousExplain | None = None
	events: list[EventExplain] | None = None
	positions: list[PositionLine]
	notes: list[str] = []


@router.get("/explain/{ticker}", response_model=ExplainResponse)
def explain(ticker: str) -> ExplainResponse:
	try:
		snapshot = accounts.load()
	except FileNotFoundError as exc:
		raise HTTPException(status_code=404, detail=str(exc))

	views = views_store.try_load()
	if views is None:
		raise HTTPException(status_code=404, detail="views.yaml not found")

	cfg = views.global_config()
	view = next((u for u in views.underlyings if u.ticker == ticker), None)
	positions = [p for p in snapshot.positions if p.underlying == ticker]
	spot, spot_source = _resolve_spot(positions, view)

	notes: list[str] = []
	cont: ContinuousExplain | None = None
	events: list[EventExplain] | None = None

	if view is None:
		notes.append(f"No view in views.yaml for {ticker}.")
	elif spot is None:
		notes.append("Spot unavailable; add current_price to views.yaml to derive moments.")
	else:
		if view.view_type == "continuous":
			cont = _explain_continuous(
				spot, view.view_horizon, view.scenarios,
				snapshot.as_of, cfg.rebalance_horizon_days,
			)
		elif view.view_type == "event":
			# A pure `event` view stores its terminal-price scenarios in
			# `scenarios` (+ view_horizon), not `events` (which are composite
			# jumps). The step-by-step derivation view is continuous-only; point
			# the user at the scenarios rather than rendering a blank card.
			notes.append(
				"Event view: its scenarios are terminal prices sampled discretely "
				"on the event date (view_horizon) when it falls inside the "
				"rebalance window. The itemized derivation shown here is available "
				"for continuous views — see this view's scenarios in the Views tab."
			)
		elif view.view_type == "composite":
			if view.continuous:
				cont = _explain_continuous(
					spot, view.continuous.view_horizon, view.continuous.scenarios,
					snapshot.as_of, cfg.rebalance_horizon_days,
				)
			events = [
				_explain_event(e, snapshot.as_of, cfg.rebalance_horizon_days)
				for e in (view.events or [])
			]

	return ExplainResponse(
		ticker=ticker,
		as_of=snapshot.as_of,
		rebalance_horizon_days=cfg.rebalance_horizon_days,
		spot=spot,
		spot_source=spot_source,
		view_type=view.view_type if view else None,
		continuous=cont,
		events=events,
		positions=[_position_line(p, snapshot.total_nav) for p in positions],
		notes=notes,
	)


# --- math (mirrors simulate._moments_from_scenarios, returns intermediates) --


def _explain_continuous(
	spot: float,
	view_horizon: _date | None,
	scenarios: list[Scenario] | None,
	as_of: _date,
	t_rebal: int,
) -> ContinuousExplain | None:
	if not view_horizon or not scenarios:
		return None
	view_days = (view_horizon - as_of).days
	if view_days <= 0:
		return None
	steps = [
		ScenarioStep(name=s.name, p=s.p, price=s.price, log_return=math.log(s.price / spot))
		for s in scenarios
	]
	mu = sum(s.p * s.log_return for s in steps)
	var = sum(s.p * (s.log_return - mu) ** 2 for s in steps)
	sigma = math.sqrt(var)
	scale = t_rebal / view_days
	return ContinuousExplain(
		view_horizon=view_horizon,
		view_days=view_days,
		scenarios=steps,
		mu_view=mu,
		sigma_view=sigma,
		mu_rebal=mu * scale,
		sigma_rebal=sigma * math.sqrt(scale),
	)


def _explain_event(event: Event, as_of: _date, t_rebal: int) -> EventExplain:
	days_to = (event.date - as_of).days
	steps = [
		EventStep(
			name=s.name,
			p=s.p,
			shock_pct=s.shock_pct,
			log_return=math.log1p(s.shock_pct / 100.0),
		)
		for s in event.scenarios
	]
	mu = sum(s.p * s.log_return for s in steps)
	var = sum(s.p * (s.log_return - mu) ** 2 for s in steps)
	return EventExplain(
		name=event.name,
		date=event.date,
		in_window=0 <= days_to <= t_rebal,
		days_to_event=days_to,
		scenarios=steps,
		mu_event=mu,
		sigma_event=math.sqrt(var),
	)


def _resolve_spot(
	positions: list[Position], view: Underlying | None,
) -> tuple[float | None, Literal["stock_position", "view", "unavailable"]]:
	# Only positive spots are usable — a zero/negative mark would blow up
	# log(price/spot); fall through to "unavailable" (the route notes it).
	stock = next((p for p in positions if isinstance(p, StockPosition)), None)
	if stock is not None and stock.current_price > 0:
		return stock.current_price, "stock_position"
	if view is not None and view.current_price is not None and view.current_price > 0:
		return view.current_price, "view"
	return None, "unavailable"


def _position_line(p: Position, total_nav: float) -> PositionLine:
	nav_pct = (p.value_base / total_nav * 100.0) if total_nav else 0.0
	if isinstance(p, OptionPosition):
		desc = f"{p.option_type} {p.strike:g} {p.expiration} × {p.qty:g} contr."
		return PositionLine(
			id=p.id, kind="option", description=desc,
			value_base=p.value_base, nav_pct=nav_pct,
		)
	return PositionLine(
		id=p.id, kind="stock",
		description=f"stock × {p.qty:g} @ {p.current_price:g}",
		value_base=p.value_base, nav_pct=nav_pct,
	)
