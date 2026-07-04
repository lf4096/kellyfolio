"""Background runner for ``engine.run`` + persisted result history.

State model
-----------
* In-memory ``_active`` dict keyed by ``run_id`` — the source of truth while
  a worker thread is alive.
* JSON snapshots in ``DATA_DIR/runs/{run_id}.json`` — persisted at every
  state transition so a restart can recover finished runs.
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
import traceback
import uuid
from datetime import datetime, timezone
from typing import Any

from kellyfolio import config, engine, report
from kellyfolio.data import accounts, providers
from kellyfolio.data import views as views_store
from kellyfolio.engine import Allocation

log = logging.getLogger(__name__)

_lock = threading.Lock()
_active: dict[str, dict[str, Any]] = {}


# Run ids double as the on-disk filename (<run_id>.json) and the API path
# segment. The current form is a local-time timestamp (matching the
# views-backup convention) so runs sort chronologically on disk, plus a short
# random suffix so two runs started in the same millisecond can't collide. The
# legacy 12-hex form is still accepted so pre-existing run files stay viewable.
RUN_ID_RE = re.compile(r"^(?:\d{8}T\d{9}-[0-9a-f]{4}|[0-9a-f]{12})$")


def _runs_dir():
	return config.DATA_DIR / "runs"


def _new_run_id() -> str:
	"""Sortable, human-readable run id: YYYYMMDDThhmmssSSS-<4 hex> (local time)."""
	t = time.time()
	stamp = time.strftime("%Y%m%dT%H%M%S", time.localtime(t))
	millis = f"{int((t % 1) * 1000):03d}"
	return f"{stamp}{millis}-{uuid.uuid4().hex[:4]}"


def start(*, n_paths: int = 10_000, seed: int = 0, provider_pref: str = "auto") -> str:
	"""Kick off a run in a daemon thread and return its id."""
	_runs_dir().mkdir(parents=True, exist_ok=True)
	run_id = _new_run_id()
	state: dict[str, Any] = {
		"run_id": run_id,
		"status": "pending",
		"created_at": _now(),
		"started_at": None,
		"completed_at": None,
		"params": {"n_paths": n_paths, "seed": seed, "provider_pref": provider_pref},
		"provider": None,
		"result": None,
		"report": None,
		"error": None,
	}
	with _lock:
		_active[run_id] = state
		snap = dict(state)
	_persist(snap)

	threading.Thread(target=_execute, args=(run_id,), daemon=True).start()
	return run_id


def get(run_id: str) -> dict[str, Any] | None:
	if not RUN_ID_RE.fullmatch(run_id):
		return None
	with _lock:
		if run_id in _active:
			return dict(_active[run_id])
	return _load_persisted(run_id)


def list_runs(limit: int = 50) -> list[dict[str, Any]]:
	"""Return summaries (one row per run), newest first."""
	seen: set[str] = set()
	out: list[dict[str, Any]] = []
	with _lock:
		for s in _active.values():
			out.append(_summary(s))
			seen.add(s["run_id"])
	runs_dir = _runs_dir()
	if runs_dir.exists():
		for p in sorted(runs_dir.glob("*.json"), reverse=True):
			if p.stem in seen:
				continue
			try:
				data = json.loads(p.read_text(encoding="utf-8"))
			except json.JSONDecodeError:
				continue
			out.append(_summary(data))
	out.sort(key=lambda r: r["created_at"], reverse=True)
	return out[:limit]


def _update(run_id: str, **patches: Any) -> dict[str, Any]:
	"""Atomic state mutation + persist. All ``_execute`` writes go through here."""
	with _lock:
		_active[run_id].update(patches)
		snap = dict(_active[run_id])
	_persist(snap)
	return snap


def _execute(run_id: str) -> None:
	with _lock:
		params = dict(_active[run_id]["params"])
	_update(run_id, status="running", started_at=_now())

	provider = None
	try:
		snapshot = accounts.load()
		views = views_store.try_load()
		if views is None:
			raise RuntimeError("views.yaml is missing")

		provider, provider_name = providers.select(params["provider_pref"])
		_update(run_id, provider=provider_name)

		allocation = engine.run(
			snapshot,
			views,
			provider,
			n_paths=params["n_paths"],
			seed=params["seed"],
		)
		_update(
			run_id,
			result=_alloc_to_dict(allocation, snapshot.base_currency),
			report=report.render(allocation),
			status="completed",
		)
	except Exception as exc:
		log.exception("run %s failed", run_id)
		_update(
			run_id,
			error=f"{type(exc).__name__}: {exc}",
			traceback=traceback.format_exc(),
			status="failed",
		)
	finally:
		if provider is not None:
			providers.close(provider)
		_update(run_id, completed_at=_now())


def _summary(state: dict[str, Any]) -> dict[str, Any]:
	result = state.get("result") or {}
	return {
		"run_id": state["run_id"],
		"status": state["status"],
		"created_at": state["created_at"],
		"completed_at": state.get("completed_at"),
		"provider": state.get("provider"),
		"n_paths": state["params"]["n_paths"],
		"gross_leverage": result.get("gross_leverage_target"),
		"expected_growth": result.get("expected_growth"),
		"error": state.get("error"),
	}


def _alloc_to_dict(alloc: Allocation, base_currency: str) -> dict[str, Any]:
	return {
		"as_of": alloc.as_of,
		"base_currency": base_currency,
		"cfg": alloc.cfg.model_dump(),
		"total_nav": alloc.total_nav,
		"rows": [
			{
				"id": r.id,
				"kind": r.kind,
				"underlying": r.underlying,
				"mode": r.mode,
				"current_weight": _safe(r.current_weight),
				"target_weight": _safe(r.target_weight),
				"value_base": _safe(r.value_base),
				"target_value_base": _safe(r.target_value_base),
				"qty": _safe(r.qty),
				"target_qty": _safe(r.target_qty),
				"mu": _safe(r.mu),
				"sigma": _safe(r.sigma),
				"implied_return": _safe(r.implied_return),
				"view_vol": _safe(r.view_vol),
				"implied_vol": _safe(r.implied_vol),
				"delta": _safe(r.delta),
			}
			for r in alloc.rows
		],
		"expected_growth": _safe(alloc.expected_growth),
		"gross_leverage_target": _safe(alloc.gross_leverage_target),
		"port_mean": _safe(alloc.port_mean),
		"port_std": _safe(alloc.port_std),
		"port_var_5": _safe(alloc.port_var_5),
		"port_worst": _safe(alloc.port_worst),
		"corr_condition": _safe(alloc.corr_condition),
		"n_paths": alloc.n_paths,
		"notes": alloc.notes,
	}


def _safe(x: float | None) -> float | None:
	"""Clamp NaN/±inf to None so JSON serialization stays browser-parseable."""
	if x is None:
		return None
	if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
		return None
	return x


def _persist(state: dict[str, Any]) -> None:
	"""Atomic write so a crash mid-dump never leaves a truncated JSON file."""
	runs_dir = _runs_dir()
	runs_dir.mkdir(parents=True, exist_ok=True)
	path = runs_dir / f"{state['run_id']}.json"
	tmp = path.with_suffix(".json.tmp")
	# allow_nan=False raises on lingering inf/NaN — surfaces the bug instead
	# of writing a non-spec JSON token (Infinity) that breaks the frontend.
	tmp.write_text(json.dumps(state, indent=2, default=str, allow_nan=False), encoding="utf-8")
	tmp.replace(path)


def _load_persisted(run_id: str) -> dict[str, Any] | None:
	path = _runs_dir() / f"{run_id}.json"
	if not path.exists():
		return None
	try:
		return json.loads(path.read_text(encoding="utf-8"))
	except json.JSONDecodeError:
		return None


def _now() -> str:
	return datetime.now(timezone.utc).isoformat()
