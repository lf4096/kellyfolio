"""Liveness + basic environment introspection."""

from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel

from kellyfolio import config
from kellyfolio.data import accounts

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
	ok: bool
	now: datetime
	data_dir: Path
	snapshot_count: int


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
	return HealthResponse(
		ok=True,
		now=datetime.now(timezone.utc),
		data_dir=config.DATA_DIR,
		snapshot_count=len(accounts.list_snapshots()),
	)
