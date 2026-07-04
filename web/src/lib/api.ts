// --- Positions --------------------------------------------------------------

export type PositionRow = {
	id: string
	kind: "stock" | "option"
	underlying: string
	exchange: string
	currency: string
	side: string
	qty: number
	current_price: number
	value_base: number
	weight: number
	option_type: string | null
	strike: number | null
	expiration: string | null
}

export type PositionsResponse = {
	as_of: string
	base_currency: string
	total_nav: number
	cash_base: number
	gross_leverage: number
	positions: PositionRow[]
}

export type RefreshResponse = {
	saved_to: string
	positions: number
	cash_currencies: number
	as_of: string
}

// --- Views ------------------------------------------------------------------

export type Scenario = { name?: string | null; p: number; price: number }
export type EventShock = { name?: string | null; p: number; shock_pct: number }
export type EventView = { name: string; date: string; scenarios: EventShock[] }
export type ContinuousView = { view_horizon: string; scenarios: Scenario[] }

export type ViewType = "continuous" | "event" | "composite"
export type MissingView = "error" | "hold" | "passive" | "skip"
export type ViewDistribution = "normal" | "cornish_fisher" | "johnson"
export type ViewShapeScaling = "none" | "cumulant"

export type Underlying = {
	ticker: string
	view_type: ViewType
	view_horizon: string | null
	scenarios: Scenario[] | null
	continuous: ContinuousView | null
	events: EventView[] | null
	current_price: number | null
	exchange: string | null
	currency: string | null
	notes: string | null
}

export type CorrelationOverride = { pair: [string, string]; rho: number }

export type ViewsFile = {
	risk_free: number | null
	kelly_fraction: number | null
	rebalance_horizon_days: number | null
	max_leverage: number | null
	max_position_weight: number | null
	short_allowed: boolean | null
	missing_view: MissingView | null
	trading_days_per_year: number | null
	history_days: number | null
	synthetic_stock_for_views: boolean | null
	higher_moment_matching: boolean | null
	view_distribution: ViewDistribution | null
	view_shape_scaling: ViewShapeScaling | null
	max_underlying_exposure: number | null
	underlyings: Underlying[]
	correlation_overrides: CorrelationOverride[]
}

export type SyncFromPositionsResponse = {
	new_entries: Underlying[]
	skipped_existing: string[]
	skipped_no_spot: string[]
	spots_fetched: string[]
}

export type TickerRef = {
	ticker: string
	exchange: string | null
	currency: string | null
}

export type RefreshPricesResponse = {
	prices: Record<string, number>
	sources: Record<string, "position" | "yfinance">
	failed: string[]
}

// Standardized warp W(Z) the simulator applies for a view shape — lets the
// chart trace the exact sampled density. kind: "normal" (identity), "cf"
// (Cornish-Fisher with applied s/k), "su" | "sb" (Johnson).
export type ShapeFitResponse = {
	kind: "normal" | "cf" | "su" | "sb"
	s: number | null
	k: number | null
	gamma: number | null
	delta: number | null
	mean: number | null
	sd: number | null
	skew_applied: number
	exkurt_applied: number
}

export type CorrelationResponse = {
	tickers: string[]
	matrix: number[][]
	condition: number | null
	uncorrelated: string[]
	provider: string
	history_days: number
}

// --- Runs -------------------------------------------------------------------

export type RunStatus = "pending" | "running" | "completed" | "failed"

export type AllocationRow = {
	id: string
	kind: string
	underlying: string
	mode: string
	current_weight: number
	target_weight: number
	value_base: number
	target_value_base: number
	qty: number | null
	target_qty: number | null
	mu: number | null
	sigma: number | null
	implied_return: number | null
	view_vol: number | null
	implied_vol: number | null
	delta: number | null
}

export type Allocation = {
	as_of: string
	base_currency: string
	cfg: Record<string, unknown>
	total_nav: number
	rows: AllocationRow[]
	// Portfolio-level stats pass through the backend's _safe() helper, which
	// maps NaN/inf to null (a degenerate zero-variance run produces null port
	// stats). Render "—", not a coerced 0.
	expected_growth: number | null
	gross_leverage_target: number | null
	port_mean: number | null
	port_std: number | null
	port_var_5: number | null
	port_worst: number | null
	corr_condition: number | null
	n_paths: number
	notes: string[]
}

export type RunSummary = {
	run_id: string
	status: RunStatus
	created_at: string
	completed_at: string | null
	provider: string | null
	n_paths: number
	gross_leverage: number | null
	expected_growth: number | null
	error: string | null
}

export type RunDetail = {
	run_id: string
	status: RunStatus
	created_at: string
	started_at: string | null
	completed_at: string | null
	params: { n_paths: number; seed: number; provider_pref: string }
	provider: string | null
	result: Allocation | null
	report: string | null
	error: string | null
	traceback?: string | null
}

export type StartRunRequest = {
	n_paths?: number
	seed?: number
	provider_pref?: "auto" | "ibkr" | "yfinance"
}

// --- Explain ----------------------------------------------------------------

export type ScenarioStep = {
	name: string | null
	p: number
	price: number
	log_return: number
}

export type EventStep = {
	name: string | null
	p: number
	shock_pct: number
	log_return: number
}

export type ContinuousExplain = {
	view_horizon: string
	view_days: number
	scenarios: ScenarioStep[]
	mu_view: number
	sigma_view: number
	mu_rebal: number
	sigma_rebal: number
}

export type EventExplain = {
	name: string
	date: string
	in_window: boolean
	days_to_event: number
	scenarios: EventStep[]
	mu_event: number
	sigma_event: number
}

export type PositionLine = {
	id: string
	kind: "stock" | "option"
	description: string
	value_base: number
	nav_pct: number
}

export type ExplainResponse = {
	ticker: string
	as_of: string
	rebalance_horizon_days: number
	spot: number | null
	spot_source: "stock_position" | "view" | "unavailable"
	view_type: ViewType | null
	continuous: ContinuousExplain | null
	events: EventExplain[] | null
	positions: PositionLine[]
	notes: string[]
}

// --- Settings ----------------------------------------------------------------

// Effective runtime configuration (read-only; edited via .env, not the UI).
export type SettingsResponse = {
	env_prefix: string
	data_dir: string
	flex_base_url: string
	flex_configured: boolean
	ibkr_host: string
	ibkr_ports: number[]
	ibkr_client_id: number
	cors_origins: string[]
}

// --- Fetch wrappers ---------------------------------------------------------

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
	const res = await fetch(path, {
		method,
		headers: { Accept: "application/json", "Content-Type": "application/json" },
		body: body !== undefined ? JSON.stringify(body) : undefined,
	})
	if (!res.ok) {
		const text = await res.text().catch(() => "")
		throw new Error(`${res.status} ${res.statusText}${text ? `: ${text}` : ""}`)
	}
	return (await res.json()) as T
}

// --- API --------------------------------------------------------------------

export const api = {
	positions: () => request<PositionsResponse>("GET", "/api/positions"),
	refreshPositions: () => request<RefreshResponse>("POST", "/api/positions/refresh"),

	getViews: () => request<ViewsFile>("GET", "/api/views"),
	putViews: (v: ViewsFile) => request<ViewsFile>("PUT", "/api/views", v),
	syncFromPositions: (existing_tickers: string[]) =>
		request<SyncFromPositionsResponse>(
			"POST",
			"/api/views/sync_from_positions",
			{ existing_tickers },
		),
	refreshPrices: (tickers: TickerRef[]) =>
		request<RefreshPricesResponse>("POST", "/api/views/refresh_prices", { tickers }),

	shapeFit: (skew: number, exkurt: number, distribution: ViewDistribution) =>
		request<ShapeFitResponse>(
			"GET",
			`/api/views/shape_fit?skew=${skew}&exkurt=${exkurt}&distribution=${distribution}`,
		),

	getCorrelation: (provider = "yfinance") =>
		request<CorrelationResponse>(
			"GET",
			`/api/correlation?provider=${encodeURIComponent(provider)}`,
		),

	listRuns: () => request<RunSummary[]>("GET", "/api/runs"),
	getRun: (id: string) => request<RunDetail>("GET", `/api/runs/${id}`),
	startRun: (req: StartRunRequest) =>
		request<{ run_id: string }>("POST", "/api/runs", req),

	explain: (ticker: string) =>
		request<ExplainResponse>("GET", `/api/explain/${encodeURIComponent(ticker)}`),

	getSettings: () => request<SettingsResponse>("GET", "/api/settings"),
}
