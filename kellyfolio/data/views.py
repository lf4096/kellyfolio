"""Load / save ``views.yaml`` and generate templates from account holdings.

Saving is atomic (write-then-rename) with rolling timestamped backups, so a
crash mid-write never corrupts the live file and the last few versions are
always recoverable. Comments in the source YAML are not preserved through a
web-UI round-trip — the accepted trade-off for not depending on ruamel.yaml.
"""

from __future__ import annotations

import shutil
import time
from datetime import date, timedelta
from pathlib import Path

import yaml

from kellyfolio import config
from kellyfolio.models import AccountSnapshot, OptionPosition, ViewsFile

MAX_BACKUPS = 10


def default_path() -> Path:
	return config.DATA_DIR / "views.yaml"


def load(path: Path | None = None) -> ViewsFile:
	"""Load and validate a views file; raise FileNotFoundError if missing."""
	path = path or default_path()
	with path.open(encoding="utf-8") as fh:
		raw = yaml.safe_load(fh) or {}
	return ViewsFile.model_validate(raw)


def try_load(path: Path | None = None) -> ViewsFile | None:
	"""Like ``load`` but returns None when the file does not exist."""
	path = path or default_path()
	if not path.exists():
		return None
	return load(path)


def save(payload: ViewsFile, path: Path | None = None) -> Path:
	"""Atomic write + timestamped backup. Returns the live path."""
	path = path or default_path()
	if path.exists():
		_backup_and_prune(path)

	path.parent.mkdir(parents=True, exist_ok=True)
	tmp = path.with_suffix(".yaml.tmp")
	data = payload.model_dump(mode="python", exclude_none=True)
	with tmp.open("w", encoding="utf-8") as fh:
		fh.write("# Edited via web UI. Comments in the previous file were not preserved.\n\n")
		yaml.safe_dump(data, fh, sort_keys=False, allow_unicode=True, default_flow_style=False)
	tmp.replace(path)
	return path


def _backup_and_prune(path: Path) -> None:
	# Append milliseconds so two saves landing in the same wall-clock second
	# don't overwrite each other's backup (sub-second click spam, retries).
	backups_dir = config.DATA_DIR / "backups"
	backups_dir.mkdir(parents=True, exist_ok=True)
	t = time.time()
	stamp = time.strftime("%Y%m%dT%H%M%S", time.localtime(t))
	millis = f"{int((t % 1) * 1000):03d}"
	stem = path.stem  # "views"
	backup = backups_dir / f"{stem}.{stamp}{millis}.yaml"
	shutil.copy2(path, backup)
	# Keep only the most recent MAX_BACKUPS files for this stem.
	existing = sorted(backups_dir.glob(f"{stem}.*.yaml"))
	for old in existing[:-MAX_BACKUPS]:
		old.unlink(missing_ok=True)


# --- template generation -------------------------------------------------------


def write_template(
	snapshot: AccountSnapshot,
	out: Path,
	*,
	default_horizon_days: int = 365,
	spots: dict[str, float] | None = None,
) -> Path:
	"""Generate ``views.yaml.template`` populated from the account snapshot.

	Each unique underlying becomes one stub entry with scenarios left empty
	for the user to fill in. If ``spots`` is provided, any option-only
	underlyings get a pre-filled ``current_price`` from the fetched quote.
	"""
	spots = spots or {}
	by_under: dict[str, list] = {}
	for p in snapshot.positions:
		by_under.setdefault(p.underlying, []).append(p)

	horizon = (snapshot.as_of + timedelta(days=default_horizon_days)).isoformat()
	lines: list[str] = []
	lines += [
		f"# Generated {date.today().isoformat()} from account snapshot {snapshot.as_of}",
		"# Fill in scenarios for each underlying before running `kellyfolio portfolio`.",
		"",
		"# --- global config -------------------------------------------------------",
		"risk_free: 0.045",
		"kelly_fraction: 0.4",
		"rebalance_horizon_days: 60",
		"max_leverage: 1.5",
		"max_position_weight: 0.25",
		"short_allowed: false",
		"missing_view: error",
		"view_distribution: johnson  # normal | cornish_fisher | johnson (skew/kurt from scenarios)",
		"",
		"# --- views ---------------------------------------------------------------",
		"underlyings:",
	]

	for ticker in sorted(by_under):
		positions = by_under[ticker]
		stock = next((p for p in positions if p.kind == "stock"), None)
		first = stock or positions[0]
		if stock:
			price_line = f"current_price: {stock.current_price}"
		elif ticker in spots:
			price_line = f"current_price: {spots[ticker]}  # auto-fetched"
		else:
			price_line = "current_price: ?  # only option positions; fill in spot manually"
		nav_pct = sum(p.value_base for p in positions) / snapshot.total_nav * 100

		lines += [
			f"  - ticker: {_yaml_str(ticker)}",
			f"    exchange: {first.exchange}",
			f"    currency: {first.currency}",
			f"    {price_line}",
			f"    # current positions on this underlying ({nav_pct:.2f}% NAV):",
		]
		for p in positions:
			lines.append(f"    #   - {_describe(p)}")
		lines += [
			"    view_type: continuous",
			f"    view_horizon: {horizon}",
			"    scenarios: []  # TODO: 3-5 price/probability points",
			"",
		]

	lines += [
		"# --- optional: override historical correlation for specific pairs --------",
		"correlation_overrides: []",
		"",
	]

	out.write_text("\n".join(lines), encoding="utf-8")
	return out


def _describe(p) -> str:
	if isinstance(p, OptionPosition):
		exp = p.expiration.strftime("%d%b%y").upper()
		return f"{p.option_type} {p.strike:g} {exp} x {p.qty:g} contr."
	return f"stock x {p.qty:g} shares"


def _yaml_str(s: str) -> str:
	"""Quote ticker if it would otherwise parse as a non-string (e.g. '100')."""
	if s.isdigit() or s != s.strip() or any(c in s for c in ":#"):
		return f"'{s}'"
	return s
