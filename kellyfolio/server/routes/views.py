"""GET / PUT views.yaml via the typed ViewsFile schema, plus view helpers."""

import logging
from datetime import timedelta

import yaml
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from kellyfolio.core import shape
from kellyfolio.data import accounts
from kellyfolio.data import views as views_store
from kellyfolio.data.providers import Instrument, YFinanceProvider, fetch_spots
from kellyfolio.models import Scenario, StockPosition, Underlying, ViewsFile

log = logging.getLogger(__name__)

router = APIRouter(tags=["views"])

# Default scenarios for a "no edge" anchor: μ ≈ 0, σ ≈ 18% — the optimizer
# leaves the position alone until the user customises it.
_BULL_MULT = 1.2
_BEAR_MULT = 0.8
_HORIZON_DAYS = 365


@router.get("/views", response_model=ViewsFile)
def get_views() -> ViewsFile:
	parsed = views_store.try_load()
	if parsed is None:
		raise HTTPException(
			status_code=404,
			detail="views.yaml not found; run `kellyfolio portfolio init` to scaffold one",
		)
	return parsed


@router.put("/views", response_model=ViewsFile)
def put_views(payload: ViewsFile) -> ViewsFile:
	# FastAPI already validated the payload as ViewsFile via the type hint;
	# the model's own validators (e.g. probability renormalization) may have
	# normalized in place — `payload` is the normalized object to persist.
	try:
		views_store.save(payload)
	except (OSError, yaml.YAMLError) as exc:
		raise HTTPException(status_code=500, detail=f"could not save views.yaml: {exc}")
	return payload


# --- shape fit (chart support) -----------------------------------------------


class ShapeFitResponse(BaseModel):
	"""Parameters of the standardized warp W(Z) the simulator would apply for
	the given view shape, so the UI can trace the exact sampled density.

	kind "normal": W(z) = z (no warp).
	kind "cf":     Cornish-Fisher with APPLIED (possibly shrunk) s, k.
	kind "su"/"sb": Johnson, W(z) = (T((z−γ)/δ) − mean)/sd.
	"""

	kind: str                      # "normal" | "cf" | "su" | "sb"
	s: float | None = None         # CF expansion coefficients (curve uses these)
	k: float | None = None
	gamma: float | None = None
	delta: float | None = None
	mean: float | None = None
	sd: float | None = None
	# Realized moments the warp actually produces (for display) — NOT the CF
	# coefficients, which differ after the polynomial + re-standardization.
	skew_applied: float = 0.0
	exkurt_applied: float = 0.0


def _cf_response(skew: float, exkurt: float) -> ShapeFitResponse:
	applied = shape.cf_applied(skew, exkurt)
	if applied is None:
		return ShapeFitResponse(kind="normal")
	s, k = applied
	real_skew, real_exkurt = shape.cf_moments(s, k)
	return ShapeFitResponse(
		kind="cf", s=s, k=k, skew_applied=real_skew, exkurt_applied=real_exkurt,
	)


@router.get("/views/shape_fit", response_model=ShapeFitResponse)
def shape_fit(
	skew: float = Query(...),
	exkurt: float = Query(...),
	distribution: str = Query(...),
) -> ShapeFitResponse:
	if distribution == "normal":
		return ShapeFitResponse(kind="normal")
	if distribution == "cornish_fisher":
		return _cf_response(skew, exkurt)
	if distribution == "johnson":
		fit = shape.fit_johnson(skew, exkurt)
		if fit is None:
			# Johnson couldn't match this shape — fall back to CF, exactly as
			# the simulator does, so the chart matches what's sampled.
			return _cf_response(skew, exkurt)
		return ShapeFitResponse(
			kind=fit.form,
			gamma=fit.gamma,
			delta=fit.delta,
			mean=fit.mean,
			sd=fit.sd,
			skew_applied=fit.skew,
			exkurt_applied=fit.exkurt,
		)
	raise HTTPException(status_code=422, detail=f"unknown distribution {distribution!r}")


# --- sync from positions ----------------------------------------------------


class SyncRequest(BaseModel):
	existing_tickers: list[str] = []


class SyncResponse(BaseModel):
	new_entries: list[Underlying]
	skipped_existing: list[str]
	skipped_no_spot: list[str]
	spots_fetched: list[str]


@router.post("/views/sync_from_positions", response_model=SyncResponse)
def sync_from_positions(req: SyncRequest) -> SyncResponse:
	"""Propose default ±20% scenarios for any held underlying not in ``existing_tickers``.

	Stock legs supply spot directly; option-only underlyings get spot from
	yfinance (no TWS dependency). Returns proposed entries WITHOUT saving —
	the frontend merges into its draft so unsaved edits compose.
	"""
	try:
		snapshot = accounts.load()
	except FileNotFoundError as exc:
		raise HTTPException(status_code=404, detail=str(exc))

	by_underlying: dict[str, list] = {}
	for p in snapshot.positions:
		by_underlying.setdefault(p.underlying, []).append(p)

	existing = set(req.existing_tickers)
	to_consider = {t: ps for t, ps in by_underlying.items() if t not in existing}
	skipped_existing = sorted(set(by_underlying) & existing)

	# Fetch underlying spot for option-only tickers (no stock leg).
	option_only = [
		t for t, ps in to_consider.items()
		if not any(isinstance(p, StockPosition) for p in ps)
	]
	spots_fetched: dict[str, float] = {}
	if option_only:
		try:
			# Currency falls back to the first option's currency; blank exchange
			# passes through symbol mapping — fine for the common US case.
			currencies = {
				t: to_consider[t][0].currency for t in option_only
			}
			instruments = [
				Instrument(ticker=t, exchange="", currency=currencies[t])
				for t in option_only
			]
			fetched, _ = fetch_spots(YFinanceProvider(), instruments)
			spots_fetched = fetched
		except Exception as exc:
			log.warning("spot fetch for option-only underlyings failed: %s", exc)

	horizon = snapshot.as_of + timedelta(days=_HORIZON_DAYS)
	new_entries: list[Underlying] = []
	skipped_no_spot: list[str] = []

	for ticker, ps in to_consider.items():
		stock = next((p for p in ps if isinstance(p, StockPosition)), None)
		if stock is not None:
			spot = stock.current_price
			exchange = stock.exchange
			currency = stock.currency
		else:
			spot = spots_fetched.get(ticker)
			exchange = None
			currency = ps[0].currency

		if spot is None or spot <= 0:
			skipped_no_spot.append(ticker)
			continue

		spot_r = round(spot, 2)
		if spot_r <= 0:
			# Sub-cent spot rounds to 0.0, which would violate Scenario.price > 0
			# and 500 the whole sync — skip it like a missing spot instead.
			skipped_no_spot.append(ticker)
			continue
		new_entries.append(Underlying(
			ticker=ticker,
			view_type="continuous",
			view_horizon=horizon,
			scenarios=[
				Scenario(name="bull", p=0.3, price=round(spot_r * _BULL_MULT, 2)),
				Scenario(name="base", p=0.4, price=spot_r),
				Scenario(name="bear", p=0.3, price=round(spot_r * _BEAR_MULT, 2)),
			],
			current_price=spot_r,
			exchange=exchange,
			currency=currency,
		))

	return SyncResponse(
		new_entries=new_entries,
		skipped_existing=skipped_existing,
		skipped_no_spot=skipped_no_spot,
		spots_fetched=list(spots_fetched.keys()),
	)


# --- refresh current prices --------------------------------------------------


class TickerRef(BaseModel):
	ticker: str
	exchange: str | None = None
	currency: str | None = None


class RefreshPricesRequest(BaseModel):
	tickers: list[TickerRef] = []


class RefreshPricesResponse(BaseModel):
	prices: dict[str, float]      # ticker -> latest spot
	sources: dict[str, str]       # ticker -> "position" | "yfinance"
	failed: list[str]             # tickers no price could be found for


@router.post("/views/refresh_prices", response_model=RefreshPricesResponse)
def refresh_prices(req: RefreshPricesRequest) -> RefreshPricesResponse:
	"""Fetch the latest spot for each requested view ticker.

	Held stock legs take spot from the latest account snapshot (most accurate,
	no network); the rest go through yfinance. Prices are returned WITHOUT
	saving — the frontend merges them into its draft so unsaved edits compose
	(same pattern as sync_from_positions).
	"""
	if not req.tickers:
		return RefreshPricesResponse(prices={}, sources={}, failed=[])

	# Snapshot stock prices, if a snapshot exists (otherwise everything is yf).
	stock_price: dict[str, float] = {}
	try:
		snapshot = accounts.load()
		for p in snapshot.positions:
			if isinstance(p, StockPosition) and p.current_price > 0:
				stock_price[p.underlying] = p.current_price
	except FileNotFoundError:
		pass

	prices: dict[str, float] = {}
	sources: dict[str, str] = {}
	need_yf: list[TickerRef] = []
	for t in req.tickers:
		if t.ticker in stock_price:
			prices[t.ticker] = stock_price[t.ticker]
			sources[t.ticker] = "position"
		else:
			need_yf.append(t)

	if need_yf:
		instruments = [
			Instrument(ticker=t.ticker, exchange=t.exchange or "", currency=t.currency or "USD")
			for t in need_yf
		]
		try:
			fetched, _ = fetch_spots(YFinanceProvider(), instruments)
		except Exception as exc:
			log.warning("price refresh via yfinance failed: %s", exc)
			fetched = {}
		for t in need_yf:
			spot = fetched.get(t.ticker)
			if spot is not None and spot > 0:
				prices[t.ticker] = round(spot, 2)
				sources[t.ticker] = "yfinance"

	failed = [t.ticker for t in req.tickers if t.ticker not in prices]
	return RefreshPricesResponse(prices=prices, sources=sources, failed=failed)
