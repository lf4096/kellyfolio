"""Trigger and inspect optimization runs."""

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from kellyfolio.server import runs as run_manager

router = APIRouter(tags=["runs"])

RunStatus = Literal["pending", "running", "completed", "failed"]


class RunStartRequest(BaseModel):
	n_paths: int = Field(default=10_000, ge=100, le=1_000_000)
	seed: int = Field(default=0)
	provider_pref: Literal["auto", "ibkr", "yfinance"] = "auto"


class RunStartResponse(BaseModel):
	run_id: str


class RunSummary(BaseModel):
	run_id: str
	status: RunStatus
	created_at: str
	completed_at: str | None = None
	provider: str | None = None
	n_paths: int
	gross_leverage: float | None = None
	expected_growth: float | None = None
	error: str | None = None


@router.post("/runs", response_model=RunStartResponse, status_code=202)
def start_run(req: RunStartRequest) -> RunStartResponse:
	run_id = run_manager.start(
		n_paths=req.n_paths,
		seed=req.seed,
		provider_pref=req.provider_pref,
	)
	return RunStartResponse(run_id=run_id)


@router.get("/runs", response_model=list[RunSummary])
def list_runs(limit: int = 50) -> list[dict]:
	return run_manager.list_runs(limit=limit)


@router.get("/runs/{run_id}")
def get_run(run_id: str) -> dict:
	# Path-traversal guard: run_id must be the 12-hex-char shape `start` produces.
	if not run_manager.RUN_ID_RE.fullmatch(run_id):
		raise HTTPException(status_code=400, detail="invalid run_id")
	state = run_manager.get(run_id)
	if state is None:
		raise HTTPException(status_code=404, detail=f"run {run_id} not found")
	return state
