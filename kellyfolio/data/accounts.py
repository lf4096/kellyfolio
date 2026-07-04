"""Account snapshot storage and loading.

Snapshots are timestamped YAML files under ``DATA_DIR/accounts/`` — one per
pull, raw broker fields preserved. Loading normalizes them into typed
``AccountSnapshot`` models.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import yaml

from kellyfolio import config
from kellyfolio.models import (
	AccountSnapshot,
	OptionPosition,
	Position,
	StockPosition,
)


# --- storage ------------------------------------------------------------------


def save_snapshot(name: str, sections: dict, on: date | None = None) -> Path:
	"""Write ``sections`` to ``DATA_DIR/<name>s/<YYYY-MM-DD>.yaml``.

	Files of the same kind live in their own subdir (e.g. ``data/accounts/``)
	so the root of the data directory stays clean — only the active config
	(views.yaml) sits at the top level.

	Atomic: writes to a sibling ``.tmp`` file then renames over the live path.
	A crash mid-dump leaves the previous snapshot intact.
	"""
	subdir = config.DATA_DIR / f"{name}s"
	subdir.mkdir(parents=True, exist_ok=True)
	stamp = (on or date.today()).isoformat()
	path = subdir / f"{stamp}.yaml"
	payload = {"name": name, "as_of": stamp, **sections}
	tmp = path.with_suffix(".yaml.tmp")
	with tmp.open("w", encoding="utf-8") as fh:
		yaml.safe_dump(payload, fh, allow_unicode=True, sort_keys=False)
	tmp.replace(path)
	return path


def list_snapshots() -> list[Path]:
	"""Return all account snapshot paths, oldest first."""
	accounts_dir = config.DATA_DIR / "accounts"
	if not accounts_dir.exists():
		return []
	return sorted(accounts_dir.glob("*.yaml"))


def latest_path() -> Path:
	"""Return the most recent snapshot path; raise if none exists."""
	candidates = list_snapshots()
	if not candidates:
		raise FileNotFoundError(
			f"No account snapshot in {config.DATA_DIR / 'accounts'}. "
			f"Run `kellyfolio pull-account` first."
		)
	return candidates[-1]


# --- loading ------------------------------------------------------------------


def load(path: Path | None = None) -> AccountSnapshot:
	"""Load and normalize one snapshot file (default: the latest)."""
	path = path or latest_path()
	with path.open(encoding="utf-8") as fh:
		raw = yaml.safe_load(fh)

	as_of = _parse_date(raw["as_of"])
	positions = [_parse_position(p) for p in raw.get("positions", []) if p]

	base_currency, cash_base = _extract_cash(raw.get("cash", []))
	total_nav = _extract_nav(raw.get("nav", []))

	return AccountSnapshot(
		as_of=as_of,
		base_currency=base_currency,
		total_nav=total_nav,
		cash_base=cash_base,
		positions=positions,
	)


def load_latest() -> AccountSnapshot | None:
	"""Load the newest snapshot, or None if there is none."""
	paths = list_snapshots()
	if not paths:
		return None
	return load(paths[-1])


# --- parsing ------------------------------------------------------------------


def _parse_position(p: dict) -> Position:
	asset = p.get("assetCategory", "").upper()
	if asset == "STK":
		return _parse_stock(p)
	if asset == "OPT":
		return _parse_option(p)
	raise ValueError(f"unsupported assetCategory: {asset!r} for symbol {p.get('symbol')!r}")


def _parse_stock(p: dict) -> StockPosition:
	symbol = str(p["symbol"]).strip()
	fx = _as_float(p.get("fxRateToBase"), default=1.0)
	# Flex reports negative `positionValue` for short positions. Store the
	# absolute value and let `side` be the single source of truth for sign
	# (consumed by `models.signed_weight` downstream). Avoids double-flipping.
	value_local = abs(_as_float(p.get("positionValue")))
	return StockPosition(
		id=f"{symbol}_{p.get('listingExchange', '')}".lower(),
		underlying=symbol,
		exchange=str(p.get("listingExchange", "")),
		currency=str(p.get("currency", "USD")),
		fx_to_base=fx,
		qty=_as_float(p.get("position")),
		current_price=_as_float(p.get("markPrice")),
		cost_basis=_as_float(p.get("costBasisPrice")),
		side=p.get("side", "Long"),
		value_local=value_local,
		value_base=value_local * fx,
	)


def _parse_option(p: dict) -> OptionPosition:
	underlying = str(p["underlyingSymbol"]).strip()
	put_call = p.get("putCall", "C").upper()[:1]
	expiry = _parse_date(p["expiry"])
	strike = _as_float(p.get("strike"))
	mult = _as_float(p.get("multiplier"), default=100.0)
	fx = _as_float(p.get("fxRateToBase"), default=1.0)
	# See _parse_stock note: store unsigned value_local, sign comes from `side`.
	value_local = abs(_as_float(p.get("positionValue")))
	occ_id = f"{underlying}_{expiry.strftime('%Y%m%d')}{put_call}{int(strike)}"
	return OptionPosition(
		id=occ_id.lower(),
		underlying=underlying,
		exchange=str(p.get("listingExchange", "")),
		currency=str(p.get("currency", "USD")),
		fx_to_base=fx,
		option_type=put_call,
		strike=strike,
		expiration=expiry,
		multiplier=mult,
		qty=_as_float(p.get("position")),
		current_price=_as_float(p.get("markPrice")),
		cost_basis=_as_float(p.get("costBasisPrice")),
		side=p.get("side", "Long"),
		value_local=value_local,
		value_base=value_local * fx,
	)


def _extract_cash(rows: list[dict]) -> tuple[str, float]:
	"""Pick the base-currency cash summary; fall back to the first entry."""
	if not rows:
		return "USD", 0.0
	summary = next(
		(r for r in rows if r.get("currency") == "BASE_SUMMARY"),
		rows[0],
	)
	return str(summary.get("currency", "USD")), _as_float(summary.get("endingCash"))


def _extract_nav(rows: list[dict]) -> float:
	if not rows:
		raise ValueError("account snapshot has no NAV section")
	total = _as_float(rows[-1].get("total"))
	if total <= 0:
		# A missing/renamed `total` field yields 0.0 here; catch it now with a
		# clear message rather than dividing by zero deep in the engine.
		raise ValueError(
			f"account snapshot NAV is {total} (expected > 0; check the Flex "
			f"query's Net Asset Value section)"
		)
	return total


def _parse_date(value) -> date:
	if isinstance(value, date):
		return value
	s = str(value).strip()
	for fmt in ("%Y-%m-%d", "%Y%m%d"):
		try:
			return datetime.strptime(s, fmt).date()
		except ValueError:
			continue
	raise ValueError(f"unrecognised date: {value!r}")


def _as_float(value, *, default: float = 0.0) -> float:
	if value is None or value == "":
		return default
	return float(value)
