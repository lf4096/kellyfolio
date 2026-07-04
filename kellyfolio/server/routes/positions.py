"""Read the latest account snapshot and expose it to the UI."""

import threading
from datetime import date

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from kellyfolio import config
from kellyfolio.data import accounts, flex
from kellyfolio.models import AccountSnapshot

router = APIRouter(tags=["positions"])

_refresh_lock = threading.Lock()


class PositionRow(BaseModel):
	id: str
	kind: str
	underlying: str
	exchange: str
	currency: str
	side: str
	qty: float
	current_price: float
	value_base: float
	weight: float
	# Option-only fields
	option_type: str | None = None
	strike: float | None = None
	expiration: date | None = None


class PositionsResponse(BaseModel):
	as_of: date
	base_currency: str
	total_nav: float
	cash_base: float
	gross_leverage: float
	positions: list[PositionRow]


def _to_rows(snap: AccountSnapshot) -> list[PositionRow]:
	rows: list[PositionRow] = []
	for p in snap.positions:
		sign = -1.0 if p.side.lower() == "short" else 1.0
		weight = sign * p.value_base / snap.total_nav if snap.total_nav else 0.0
		base = PositionRow(
			id=p.id,
			kind=p.kind,
			underlying=p.underlying,
			exchange=p.exchange,
			currency=p.currency,
			side=p.side,
			qty=p.qty,
			current_price=p.current_price,
			value_base=p.value_base,
			weight=weight,
		)
		if p.kind == "option":
			base.option_type = p.option_type
			base.strike = p.strike
			base.expiration = p.expiration
		rows.append(base)
	return rows


class RefreshResponse(BaseModel):
	saved_to: str
	positions: int
	cash_currencies: int
	as_of: str


@router.post("/positions/refresh", response_model=RefreshResponse)
def refresh_positions() -> RefreshResponse:
	"""Pull a fresh snapshot from IBKR Flex Web Service and persist it.

	Idempotency: only one refresh in flight at a time — concurrent callers get
	409 instead of stacking up 5–30s Flex pulls that race on the same file.
	"""
	if not _refresh_lock.acquire(blocking=False):
		raise HTTPException(status_code=409, detail="refresh already in progress")
	try:
		try:
			token, query_id = config.flex_credentials()
		except RuntimeError as exc:
			raise HTTPException(status_code=400, detail=str(exc))
		try:
			snap = flex.fetch_account_snapshot(token, query_id)
		except Exception as exc:
			raise HTTPException(status_code=502, detail=f"flex fetch failed: {exc}")
		path = accounts.save_snapshot("account", snap)
		return RefreshResponse(
			saved_to=str(path),
			positions=len(snap.get("positions", [])),
			cash_currencies=len(snap.get("cash", [])),
			as_of=path.stem,
		)
	finally:
		_refresh_lock.release()


@router.get("/positions", response_model=PositionsResponse)
def get_positions() -> PositionsResponse:
	snap = accounts.load_latest()
	if snap is None:
		raise HTTPException(
			status_code=404,
			detail="no account snapshot found; run `kellyfolio pull-account` first",
		)
	rows = _to_rows(snap)
	gross = sum(abs(r.weight) for r in rows)
	return PositionsResponse(
		as_of=snap.as_of,
		base_currency=snap.base_currency,
		total_nav=snap.total_nav,
		cash_base=snap.cash_base,
		gross_leverage=gross,
		positions=rows,
	)
