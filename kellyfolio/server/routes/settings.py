"""Read-only view of the effective runtime configuration.

Secrets are reported as configured/not-configured booleans only — their
values never leave the server. Editing happens in ``.env`` (see
.env.example); domain configuration (scenarios, Kelly fraction, caps) is
edited on the Views page instead.
"""

from fastapi import APIRouter
from pydantic import BaseModel

from kellyfolio import config

router = APIRouter(tags=["settings"])


class SettingsResponse(BaseModel):
	env_prefix: str
	data_dir: str
	flex_base_url: str
	flex_configured: bool          # token + query id both present
	ibkr_host: str
	ibkr_ports: list[int]
	ibkr_client_id: int
	cors_origins: list[str]


@router.get("/settings", response_model=SettingsResponse)
def get_settings() -> SettingsResponse:
	return SettingsResponse(
		env_prefix=config.ENV_PREFIX,
		data_dir=str(config.DATA_DIR),
		flex_base_url=config.FLEX_BASE_URL,
		flex_configured=config.flex_configured(),
		ibkr_host=config.IBKR_HOST,
		ibkr_ports=list(config.IBKR_PORTS),
		ibkr_client_id=config.IBKR_CLIENT_ID,
		cors_origins=config.CORS_ORIGINS,
	)
