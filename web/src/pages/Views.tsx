import { useEffect, useMemo, useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
	AlertCircle,
	DollarSign,
	Loader2,
	Plus,
	RefreshCw,
	Save,
	Trash2,
} from "lucide-react"
import { toast } from "sonner"

import {
	api,
	type CorrelationOverride,
	type EventShock,
	type EventView,
	type Scenario,
	type Underlying,
	type ViewDistribution,
	type ViewType,
	type ViewsFile,
} from "@/lib/api"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Separator } from "@/components/ui/separator"
import { Textarea } from "@/components/ui/textarea"
import {
	Select,
	SelectContent,
	SelectItem,
	SelectTrigger,
	SelectValue,
} from "@/components/ui/select"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import {
	Table,
	TableBody,
	TableCell,
	TableHead,
	TableHeader,
	TableRow,
} from "@/components/ui/table"
import {
	ScenarioDensityChart,
	ScenarioStemChart,
	ShockStemChart,
	fitScenarioMoments,
} from "@/components/scenario-chart"
import { PageHeader } from "@/components/page-header"
import { cn, fmtNumber, fmtPct } from "@/lib/utils"

export function Views() {
	const qc = useQueryClient()
	const { data, isLoading, error } = useQuery({
		queryKey: ["views"],
		queryFn: api.getViews,
	})
	const [draft, setDraft] = useState<ViewsFile | null>(null)
	const [selected, setSelected] = useState<string | null>(null)

	useEffect(() => {
		if (data && !draft) setDraft(deepClone(data))
	}, [data, draft])

	useEffect(() => {
		if (draft && !selected && draft.underlyings.length > 0) {
			setSelected(draft.underlyings[0].ticker)
		}
	}, [draft, selected])

	const sync = useMutation({
		mutationFn: () =>
			api.syncFromPositions(draft?.underlyings.map((u) => u.ticker) ?? []),
		onSuccess: (r) => {
			if (r.new_entries.length === 0) {
				const bits: string[] = []
				if (r.skipped_existing.length) bits.push(`${r.skipped_existing.length} already present`)
				if (r.skipped_no_spot.length) bits.push(`${r.skipped_no_spot.length} no spot`)
				toast.info(`No new underlyings — ${bits.join(", ") || "nothing to sync"}`)
				return
			}
			setDraft((d) => ({ ...d!, underlyings: [...d!.underlyings, ...r.new_entries] }))
			setSelected(r.new_entries[0].ticker)
			const added = r.new_entries.map((u) => u.ticker)
			const bits = [`Added ${added.length}: ${added.join(", ")}`]
			if (r.spots_fetched.length)
				bits.push(`${r.spots_fetched.length} spot${r.spots_fetched.length > 1 ? "s" : ""} via yfinance`)
			if (r.skipped_existing.length)
				bits.push(`${r.skipped_existing.length} already present`)
			if (r.skipped_no_spot.length)
				bits.push(`${r.skipped_no_spot.length} no spot: ${r.skipped_no_spot.join(", ")}`)
			toast.success(bits.join(" · "))
		},
		onError: (err) => toast.error(`Sync failed: ${(err as Error).message}`),
	})

	const refreshPrices = useMutation({
		mutationFn: () =>
			api.refreshPrices(
				draft?.underlyings.map((u) => ({
					ticker: u.ticker,
					exchange: u.exchange,
					currency: u.currency,
				})) ?? [],
			),
		onSuccess: (r) => {
			const n = Object.keys(r.prices).length
			if (n === 0) {
				toast.info(
					r.failed.length
						? `No prices found for: ${r.failed.join(", ")}`
						: "No tickers to refresh",
				)
				return
			}
			setDraft((d) => ({
				...d!,
				underlyings: d!.underlyings.map((u) =>
					r.prices[u.ticker] != null
						? { ...u, current_price: r.prices[u.ticker] }
						: u,
				),
			}))
			const fromPos = Object.values(r.sources).filter((s) => s === "position").length
			const fromYf = Object.values(r.sources).filter((s) => s === "yfinance").length
			const bits = [`Updated ${n} price${n > 1 ? "s" : ""}`]
			if (fromPos) bits.push(`${fromPos} from snapshot`)
			if (fromYf) bits.push(`${fromYf} via yfinance`)
			if (r.failed.length) bits.push(`${r.failed.length} failed: ${r.failed.join(", ")}`)
			toast.success(bits.join(" · ") + " — review and Save")
		},
		onError: (err) => toast.error(`Price refresh failed: ${(err as Error).message}`),
	})

	const save = useMutation({
		mutationFn: async (v: ViewsFile) => {
			const renormalized = countRenormalizations(v)
			const saved = await api.putViews(v)
			return { saved, renormalized }
		},
		onSuccess: ({ saved, renormalized }) => {
			setDraft(deepClone(saved))
			qc.setQueryData(["views"], saved)
			// Explain derives from the saved view; drop its cache so a mounted
			// Explain page for an edited ticker doesn't show stale μ/σ.
			qc.invalidateQueries({ queryKey: ["explain"] })
			if (renormalized > 0) {
				toast.success(
					`views.yaml saved (${renormalized} scenario block${renormalized > 1 ? "s" : ""} renormalized)`,
				)
			} else {
				toast.success("views.yaml saved")
			}
		},
		onError: (err) => toast.error(`Save failed: ${(err as Error).message}`),
	})

	const dirty = useMemo(() => {
		if (!data || !draft) return false
		return JSON.stringify(data) !== JSON.stringify(draft)
	}, [data, draft])

	// Pre-flight validation: a human-readable reason the draft can't be saved
	// (incomplete view, out-of-range probability, bad horizon, …), or null when
	// it's valid. Blocks the save instead of letting the backend 422.
	const saveBlock = useMemo(() => (draft ? validationError(draft) : null), [draft])

	if (isLoading) {
		return (
			<div className="flex h-64 items-center justify-center text-muted-foreground">
				<Loader2 className="mr-2 h-4 w-4 animate-spin" /> Loading views…
			</div>
		)
	}
	if (error || !draft) {
		return (
			<Card className="border-destructive/50">
				<CardHeader className="flex flex-row items-center gap-2 space-y-0">
					<AlertCircle className="h-4 w-4 text-destructive" />
					<CardTitle className="text-destructive">Failed to load views.yaml</CardTitle>
				</CardHeader>
				<CardContent className="text-sm text-destructive">
					{(error as Error)?.message ?? "no data"}
				</CardContent>
			</Card>
		)
	}

	const current = draft.underlyings.find((u) => u.ticker === selected) ?? null

	function update(patch: Partial<ViewsFile>) {
		setDraft({ ...draft!, ...patch })
	}

	function updateUnderlying(ticker: string, patch: Partial<Underlying>) {
		setDraft({
			...draft!,
			underlyings: draft!.underlyings.map((u) =>
				u.ticker === ticker ? { ...u, ...patch } : u,
			),
		})
		// Renames invalidate the selected ticker key — point it at the new name
		// so the editor stays mounted on the same row.
		if (patch.ticker && patch.ticker !== ticker && selected === ticker) {
			setSelected(patch.ticker)
		}
	}

	function removeUnderlying(ticker: string) {
		setDraft({
			...draft!,
			underlyings: draft!.underlyings.filter((u) => u.ticker !== ticker),
		})
		if (selected === ticker) setSelected(draft!.underlyings[0]?.ticker ?? null)
	}

	function addUnderlying() {
		const blank: Underlying = {
			ticker: `NEW${draft!.underlyings.length + 1}`,
			view_type: "continuous",
			view_horizon: new Date(Date.now() + 365 * 86400_000).toISOString().slice(0, 10),
			scenarios: [],
			continuous: null,
			events: null,
			current_price: null,
			exchange: null,
			currency: "USD",
			notes: null,
		}
		setDraft({ ...draft!, underlyings: [...draft!.underlyings, blank] })
		setSelected(blank.ticker)
	}


	return (
		<div className="space-y-6">
			<PageHeader
				title="Views"
				description={
					<>
						Per-underlying scenarios + global Kelly config. Edits write to
						<code className="ml-1 rounded bg-muted px-1.5 py-0.5">views.yaml</code>.
					</>
				}
			>
				{dirty && !saveBlock && (
					<span className="flex items-center gap-1.5 text-xs text-warning">
						<span className="h-1.5 w-1.5 animate-pulse rounded-full bg-warning" />
						unsaved changes
					</span>
				)}
				<Button
					onClick={() => save.mutate(draft)}
					disabled={!dirty || !!saveBlock || save.isPending}
					title={saveBlock ?? undefined}
				>
					{save.isPending ? <Loader2 className="animate-spin" /> : <Save />}
					{saveBlock ? saveBlock : dirty ? "Save changes" : "No changes"}
				</Button>
			</PageHeader>

			<GlobalConfigCard draft={draft} onChange={update} />

			<Card>
				<CardHeader className="flex flex-row items-center justify-between space-y-0">
					<CardTitle>Underlyings ({draft.underlyings.length})</CardTitle>
					<div className="flex gap-2">
						<Button
							variant="outline"
							size="sm"
							onClick={() => refreshPrices.mutate()}
							disabled={refreshPrices.isPending || draft.underlyings.length === 0}
							title="Pull the latest spot for every underlying (held legs from the snapshot, the rest via yfinance) into current_price — review, then Save"
						>
							{refreshPrices.isPending ? (
								<Loader2 className="animate-spin" />
							) : (
								<DollarSign />
							)}
							Refresh prices
						</Button>
						<Button
							variant="outline"
							size="sm"
							onClick={() => sync.mutate()}
							disabled={sync.isPending}
							title="Add any held underlying not yet in views, with placeholder ±20% scenarios"
						>
							{sync.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />}
							Sync from positions
						</Button>
					</div>
				</CardHeader>
				<CardContent>
					<div className="grid gap-6 md:grid-cols-[220px_1fr]">
						<aside className="space-y-1">
							{draft.underlyings.map((u) => (
								<button
									key={u.ticker}
									onClick={() => setSelected(u.ticker)}
									className={cn(
										"flex w-full items-center justify-between gap-2 rounded-md px-3 py-2 text-left text-sm transition-colors",
										selected === u.ticker
											? "bg-secondary text-secondary-foreground"
											: "hover:bg-secondary/50",
									)}
								>
									<span className="min-w-0">
										<span className="flex items-center gap-1.5 font-medium">
											{u.ticker}
											{!underlyingProbsValid(u) && (
												<span
													className="h-1.5 w-1.5 shrink-0 rounded-full bg-negative"
													title="Scenario probabilities don't total ~100%"
												/>
											)}
										</span>
										{u.current_price != null && (
											<span className="block truncate text-[11px] tabular-nums text-muted-foreground">
												{fmtNumber(u.current_price)}
											</span>
										)}
									</span>
									<Badge variant="outline" className="shrink-0 text-[10px]">
										{u.view_type}
									</Badge>
								</button>
							))}
							<Button
								variant="outline"
								size="sm"
								className="w-full"
								onClick={addUnderlying}
							>
								<Plus /> Add underlying
							</Button>
						</aside>

						<section>
							{current ? (
								<UnderlyingEditor
									underlying={current}
									distribution={effectiveDistribution(draft)}
									onChange={(patch) => updateUnderlying(current.ticker, patch)}
									onDelete={() => removeUnderlying(current.ticker)}
								/>
							) : (
								<div className="text-sm text-muted-foreground">
									Select an underlying or add a new one.
								</div>
							)}
						</section>
					</div>
				</CardContent>
			</Card>

			<CorrelationMatrixCard
				underlyings={draft.underlyings}
				overrides={draft.correlation_overrides}
				onChange={(overrides) => update({ correlation_overrides: overrides })}
			/>
		</div>
	)
}

// --- Global config ----------------------------------------------------------

function GlobalConfigCard({
	draft,
	onChange,
}: {
	draft: ViewsFile
	onChange: (patch: Partial<ViewsFile>) => void
}) {
	return (
		<Card>
			<CardHeader>
				<CardTitle>Global config</CardTitle>
			</CardHeader>
			<CardContent>
				<div className="grid gap-4 md:grid-cols-3">
					<NumberField
						label="Risk-free rate"
						value={draft.risk_free}
						onChange={(v) => onChange({ risk_free: v })}
						step={0.005}
					/>
					<NumberField
						label="Kelly fraction"
						value={draft.kelly_fraction}
						onChange={(v) => onChange({ kelly_fraction: v })}
						step={0.05}
					/>
					<NumberField
						label="Rebalance horizon (days)"
						value={draft.rebalance_horizon_days}
						onChange={(v) => onChange({ rebalance_horizon_days: v })}
						integer
					/>
					<NumberField
						label="Max leverage"
						value={draft.max_leverage}
						onChange={(v) => onChange({ max_leverage: v })}
						step={0.1}
					/>
					<NumberField
						label="Max position weight"
						value={draft.max_position_weight}
						onChange={(v) => onChange({ max_position_weight: v })}
						step={0.05}
					/>
					<div className="space-y-1.5">
						<Label>Missing view policy</Label>
						<Select
							value={draft.missing_view ?? "error"}
							onValueChange={(v) => onChange({ missing_view: v as ViewsFile["missing_view"] })}
						>
							<SelectTrigger>
								<SelectValue />
							</SelectTrigger>
							<SelectContent>
								<SelectItem value="error">error</SelectItem>
								<SelectItem value="hold">hold</SelectItem>
								<SelectItem value="passive">passive</SelectItem>
								<SelectItem value="skip">skip</SelectItem>
							</SelectContent>
						</Select>
					</div>
					<div className="space-y-1.5">
						<Label>View distribution</Label>
						<Select
							value={effectiveDistribution(draft)}
							onValueChange={(v) =>
								onChange({ view_distribution: v as ViewDistribution })
							}
						>
							<SelectTrigger>
								<SelectValue />
							</SelectTrigger>
							<SelectContent>
								<SelectItem value="normal">normal (μ/σ only)</SelectItem>
								<SelectItem value="cornish_fisher">
									cornish_fisher (approx. skew/kurt)
								</SelectItem>
								<SelectItem value="johnson">johnson (exact skew/kurt)</SelectItem>
							</SelectContent>
						</Select>
					</div>
					<div className="space-y-1.5">
						<Label>Shape scaling to horizon</Label>
						<Select
							value={draft.view_shape_scaling ?? "none"}
							onValueChange={(v) =>
								onChange({ view_shape_scaling: v as ViewsFile["view_shape_scaling"] })
							}
						>
							<SelectTrigger>
								<SelectValue />
							</SelectTrigger>
							<SelectContent>
								<SelectItem value="none">none (view shape as-is)</SelectItem>
								<SelectItem value="cumulant">
									cumulant (more shape at shorter windows)
								</SelectItem>
							</SelectContent>
						</Select>
					</div>
					<NumberField
						label="Max underlying exposure (Δ-adj, empty = off)"
						value={draft.max_underlying_exposure}
						onChange={(v) => onChange({ max_underlying_exposure: v })}
						step={0.05}
					/>
				</div>
			</CardContent>
		</Card>
	)
}

// --- Underlying editor ------------------------------------------------------

function UnderlyingEditor({
	underlying: u,
	distribution,
	onChange,
	onDelete,
}: {
	underlying: Underlying
	distribution: ViewDistribution
	onChange: (patch: Partial<Underlying>) => void
	onDelete: () => void
}) {
	return (
		<div className="space-y-4">
			<div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
				<div className="space-y-1.5">
					<Label>Ticker</Label>
					<Input
						value={u.ticker}
						onChange={(e) => onChange({ ticker: e.target.value })}
					/>
				</div>
				<div className="space-y-1.5">
					<Label>Exchange</Label>
					<Input
						value={u.exchange ?? ""}
						onChange={(e) => onChange({ exchange: e.target.value || null })}
					/>
				</div>
				<div className="space-y-1.5">
					<Label>Currency</Label>
					<Input
						value={u.currency ?? ""}
						onChange={(e) => onChange({ currency: e.target.value || null })}
					/>
				</div>
				<NumberField
					label="Current price"
					value={u.current_price}
					onChange={(v) => onChange({ current_price: v })}
					step={0.01}
				/>
			</div>

			<div className="space-y-1.5">
				<Label>Notes</Label>
				<Textarea
					value={u.notes ?? ""}
					onChange={(e) => onChange({ notes: e.target.value || null })}
					placeholder="Rationale, calibration date, sources…"
					rows={3}
					className="text-xs leading-relaxed"
				/>
			</div>

			<Separator />

			<Tabs
				value={u.view_type}
				onValueChange={(v) => {
					const next = v as ViewType
					// Switching to composite seeds the baseline from the existing
					// scenarios/horizon so continuous work isn't stranded; the user
					// then just adds events (the save guard asks for at least one).
					if (next === "composite" && !u.continuous) {
						onChange({
							view_type: "composite",
							continuous: {
								view_horizon: u.view_horizon ?? "",
								scenarios: u.scenarios ?? [],
							},
							events: u.events ?? [],
						})
					} else {
						onChange({ view_type: next })
					}
				}}
			>
				<TabsList>
					<TabsTrigger value="continuous">Continuous</TabsTrigger>
					<TabsTrigger value="event">Event</TabsTrigger>
					<TabsTrigger value="composite">Composite</TabsTrigger>
				</TabsList>

				<TabsContent value="continuous" className="space-y-4">
					<HorizonAndScenarios
						horizon={u.view_horizon}
						scenarios={u.scenarios ?? []}
						spot={u.current_price}
						distribution={distribution}
						onHorizonChange={(v) => onChange({ view_horizon: v })}
						onScenariosChange={(s) => onChange({ scenarios: s })}
					/>
				</TabsContent>

				<TabsContent value="event" className="space-y-4">
					<EventScenarios
						horizon={u.view_horizon}
						scenarios={u.scenarios ?? []}
						spot={u.current_price}
						onHorizonChange={(v) => onChange({ view_horizon: v })}
						onScenariosChange={(s) => onChange({ scenarios: s })}
					/>
				</TabsContent>

				<TabsContent value="composite" className="space-y-6">
					<div className="space-y-3">
						<h4 className="text-sm font-medium">Continuous baseline</h4>
						<HorizonAndScenarios
							horizon={u.continuous?.view_horizon ?? null}
							scenarios={u.continuous?.scenarios ?? []}
							spot={u.current_price}
							distribution={distribution}
							onHorizonChange={(v) =>
								onChange({
									continuous: {
										view_horizon: v ?? "",
										scenarios: u.continuous?.scenarios ?? [],
									},
								})
							}
							onScenariosChange={(s) =>
								onChange({
									continuous: {
										view_horizon: u.continuous?.view_horizon ?? "",
										scenarios: s,
									},
								})
							}
						/>
					</div>
					<div className="space-y-3">
						<h4 className="text-sm font-medium">Events</h4>
						<EventsList
							events={u.events ?? []}
							onChange={(e) => onChange({ events: e })}
						/>
					</div>
				</TabsContent>
			</Tabs>

			<Separator />

			<div className="flex justify-end">
				<Button variant="destructive" size="sm" onClick={onDelete}>
					<Trash2 /> Delete underlying
				</Button>
			</div>
		</div>
	)
}

// --- Scenario table + horizon ----------------------------------------------

function HorizonAndScenarios({
	horizon,
	scenarios,
	spot,
	distribution,
	onHorizonChange,
	onScenariosChange,
}: {
	horizon: string | null
	scenarios: Scenario[]
	spot: number | null
	distribution: ViewDistribution
	onHorizonChange: (v: string | null) => void
	onScenariosChange: (s: Scenario[]) => void
}) {
	const moments = fitScenarioMoments(spot, scenarios)
	const viewDays = horizon ? daysUntil(horizon) : null
	// Annualize the view-horizon log-return moments on a calendar-day basis (to
	// match the calendar-day view horizon): μ·365/d, σ·√(365/d).
	const ann =
		moments && viewDays && viewDays > 0
			? {
					mu: (moments.mu * 365) / viewDays,
					sigma: moments.sigma * Math.sqrt(365 / viewDays),
				}
			: null

	return (
		<div className="space-y-4">
			<div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-4">
				<div className="w-full space-y-1.5 sm:w-auto">
					<Label>View horizon</Label>
					<Input
						type="date"
						value={horizon ?? ""}
						onChange={(e) => onHorizonChange(e.target.value || null)}
					/>
				</div>
				<div className="flex items-end gap-5">
					<MomentStat
						label="Exp. return (ann.)"
						value={ann ? fmtPct(ann.mu) : "—"}
						title="Probability-weighted mean log-return, annualized (continuous compounding)"
					/>
					<MomentStat
						label="Volatility (ann.)"
						value={ann ? fmtPct(ann.sigma) : "—"}
						title="Stdev of scenario log-returns, annualized (√time scaling)"
					/>
					<ProbSum items={scenarios} className="text-sm" />
				</div>
			</div>

			<ScenarioRows scenarios={scenarios} onScenariosChange={onScenariosChange} />

			<ScenarioDensityChart
				spot={spot}
				scenarios={scenarios}
				distribution={distribution}
			/>
		</div>
	)
}

// Price-scenario editor for an `event` view: the same scenario table as a
// continuous view (both store prices in `scenarios` + a date in `view_horizon`),
// but the horizon is the event date and the distribution is sampled discretely
// on that date — so it gets the discrete stem chart, not a fitted density.
function EventScenarios({
	horizon,
	scenarios,
	spot,
	onHorizonChange,
	onScenariosChange,
}: {
	horizon: string | null
	scenarios: Scenario[]
	spot: number | null
	onHorizonChange: (v: string | null) => void
	onScenariosChange: (s: Scenario[]) => void
}) {
	const valid = scenarios.filter((s) => s.p > 0 && s.price > 0)
	const pSum = valid.reduce((acc, s) => acc + s.p, 0)
	const expPrice =
		pSum > 0 ? valid.reduce((acc, s) => acc + (s.p / pSum) * s.price, 0) : null

	return (
		<div className="space-y-4">
			<div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-4">
				<div className="w-full space-y-1.5 sm:w-auto">
					<Label>Event date</Label>
					<Input
						type="date"
						value={horizon ?? ""}
						onChange={(e) => onHorizonChange(e.target.value || null)}
					/>
				</div>
				<div className="flex items-end gap-5">
					<MomentStat
						label="Exp. price"
						value={expPrice != null ? fmtNumber(expPrice) : "—"}
						title="Probability-weighted terminal price on the event date"
					/>
					<ProbSum items={scenarios} className="text-sm" />
				</div>
			</div>

			<ScenarioRows scenarios={scenarios} onScenariosChange={onScenariosChange} />

			<ScenarioStemChart spot={spot} scenarios={scenarios} />
		</div>
	)
}

// The name / probability / price table shared by the continuous and event
// editors — both represent a distribution over terminal prices.
function ScenarioRows({
	scenarios,
	onScenariosChange,
}: {
	scenarios: Scenario[]
	onScenariosChange: (s: Scenario[]) => void
}) {
	function update(idx: number, patch: Partial<Scenario>) {
		onScenariosChange(scenarios.map((s, i) => (i === idx ? { ...s, ...patch } : s)))
	}
	function add() {
		onScenariosChange([...scenarios, { name: "", p: 0, price: 0 }])
	}
	function remove(idx: number) {
		onScenariosChange(scenarios.filter((_, i) => i !== idx))
	}

	return (
		<>
			<Table>
				<TableHeader>
					<TableRow>
						<TableHead>Name</TableHead>
						<TableHead className="text-right">Probability</TableHead>
						<TableHead className="text-right">Price</TableHead>
						<TableHead />
					</TableRow>
				</TableHeader>
				<TableBody>
					{scenarios.map((s, i) => (
						<TableRow key={i}>
							<TableCell>
								<Input
									value={s.name ?? ""}
									onChange={(e) => update(i, { name: e.target.value || null })}
									placeholder="e.g. bull"
								/>
							</TableCell>
							<TableCell className="text-right">
								<PercentInput
									value={s.p}
									onChange={(p) => update(i, { p })}
								/>
							</TableCell>
							<TableCell className="text-right">
								<Input
									type="number"
									step={0.01}
									value={s.price}
									onChange={(e) => update(i, { price: Number(e.target.value) })}
									className="text-right tabular-nums"
								/>
							</TableCell>
							<TableCell>
								<Button variant="ghost" size="icon" onClick={() => remove(i)}>
									<Trash2 />
								</Button>
							</TableCell>
						</TableRow>
					))}
				</TableBody>
			</Table>
			<Button variant="outline" size="sm" onClick={add}>
				<Plus /> Add scenario
			</Button>
		</>
	)
}

// --- Events -----------------------------------------------------------------

function EventsList({
	events,
	onChange,
}: {
	events: EventView[]
	onChange: (e: EventView[]) => void
}) {
	function add() {
		onChange([
			...events,
			{ name: "earnings", date: new Date().toISOString().slice(0, 10), scenarios: [] },
		])
	}
	function update(idx: number, patch: Partial<EventView>) {
		onChange(events.map((e, i) => (i === idx ? { ...e, ...patch } : e)))
	}
	function remove(idx: number) {
		onChange(events.filter((_, i) => i !== idx))
	}

	return (
		<div className="space-y-4">
			{events.length === 0 && (
				<div className="text-sm text-muted-foreground">No events. Add one below.</div>
			)}
			{events.map((ev, i) => (
				<Card key={i} className="border-dashed">
					<CardContent className="space-y-4 pt-6">
						<div className="grid gap-4 md:grid-cols-[1fr_1fr_auto]">
							<div className="space-y-1.5">
								<Label>Name</Label>
								<Input
									value={ev.name}
									onChange={(e) => update(i, { name: e.target.value })}
								/>
							</div>
							<div className="space-y-1.5">
								<Label>Date</Label>
								<Input
									type="date"
									value={ev.date}
									onChange={(e) => update(i, { date: e.target.value })}
								/>
							</div>
							<div className="flex items-end">
								<Button variant="ghost" size="icon" onClick={() => remove(i)}>
									<Trash2 />
								</Button>
							</div>
						</div>
						<ShocksTable
							shocks={ev.scenarios}
							onChange={(s) => update(i, { scenarios: s })}
						/>
					</CardContent>
				</Card>
			))}
			<Button variant="outline" size="sm" onClick={add}>
				<Plus /> Add event
			</Button>
		</div>
	)
}

function ShocksTable({
	shocks,
	onChange,
}: {
	shocks: EventShock[]
	onChange: (s: EventShock[]) => void
}) {
	function update(idx: number, patch: Partial<EventShock>) {
		onChange(shocks.map((s, i) => (i === idx ? { ...s, ...patch } : s)))
	}
	function add() {
		onChange([...shocks, { name: "", p: 0, shock_pct: 0 }])
	}
	function remove(idx: number) {
		onChange(shocks.filter((_, i) => i !== idx))
	}

	return (
		<div className="space-y-2">
			<div className="flex items-center justify-between">
				<Label className="text-xs">Shock scenarios</Label>
				<ProbSum items={shocks} className="text-xs" />
			</div>
			<Table>
				<TableHeader>
					<TableRow>
						<TableHead>Name</TableHead>
						<TableHead className="text-right">Probability</TableHead>
						<TableHead className="text-right">Shock %</TableHead>
						<TableHead />
					</TableRow>
				</TableHeader>
				<TableBody>
					{shocks.map((s, i) => (
						<TableRow key={i}>
							<TableCell>
								<Input
									value={s.name ?? ""}
									onChange={(e) => update(i, { name: e.target.value || null })}
									placeholder="e.g. beat"
								/>
							</TableCell>
							<TableCell className="text-right">
								<PercentInput
									value={s.p}
									onChange={(p) => update(i, { p })}
								/>
							</TableCell>
							<TableCell className="text-right">
								<Input
									type="number"
									step={1}
									value={s.shock_pct}
									onChange={(e) => update(i, { shock_pct: Number(e.target.value) })}
									className="text-right tabular-nums"
								/>
							</TableCell>
							<TableCell>
								<Button variant="ghost" size="icon" onClick={() => remove(i)}>
									<Trash2 />
								</Button>
							</TableCell>
						</TableRow>
					))}
				</TableBody>
			</Table>
			<Button variant="outline" size="sm" onClick={add}>
				<Plus /> Add shock
			</Button>

			<ShockStemChart shocks={shocks} />
		</div>
	)
}

// --- Correlation overrides matrix -------------------------------------------

function pairKey(a: string, b: string): string {
	return a < b ? `${a}|${b}` : `${b}|${a}`
}

function CorrelationMatrixCard({
	underlyings,
	overrides,
	onChange,
}: {
	underlyings: Underlying[]
	overrides: CorrelationOverride[]
	onChange: (next: CorrelationOverride[]) => void
}) {
	const tickers = underlyings.map((u) => u.ticker)
	const map = useMemo(() => {
		const m = new Map<string, number>()
		for (const o of overrides) m.set(pairKey(o.pair[0], o.pair[1]), o.rho)
		return m
	}, [overrides])

	// Historical (Ledoit-Wolf shrunk) correlations — the value empty cells fall
	// back to. Fetched on demand (needs a market-data history pull).
	const [showHist, setShowHist] = useState(false)
	const histQ = useQuery({
		queryKey: ["correlation"],
		queryFn: () => api.getCorrelation(),
		enabled: showHist,
		staleTime: 5 * 60 * 1000,
	})
	const histMap = useMemo(() => {
		const m = new Map<string, number>()
		const d = histQ.data
		if (d) {
			for (let i = 0; i < d.tickers.length; i++)
				for (let j = 0; j < i; j++)
					m.set(pairKey(d.tickers[i], d.tickers[j]), d.matrix[i][j])
		}
		return m
	}, [histQ.data])

	function setCell(a: string, b: string, rho: number | null) {
		const key = pairKey(a, b)
		const filtered = overrides.filter(
			(o) => pairKey(o.pair[0], o.pair[1]) !== key,
		)
		if (rho == null || Number.isNaN(rho)) {
			onChange(filtered)
		} else {
			onChange([...filtered, { pair: [a, b], rho }])
		}
	}

	const staleOverrides = overrides.filter(
		(o) => !tickers.includes(o.pair[0]) || !tickers.includes(o.pair[1]),
	)

	return (
		<Card>
			<CardHeader>
				<div className="flex items-start justify-between gap-3">
					<div>
						<CardTitle>Correlation overrides</CardTitle>
						<p className="text-xs text-muted-foreground">
							Override historical correlations between underlyings. Empty cells fall back to the
							sample (Ledoit-Wolf shrunk) value — shown faint once loaded. Non-PSD matrices are repaired automatically.
						</p>
					</div>
					<Button
						variant="outline"
						size="sm"
						onClick={() => (showHist ? histQ.refetch() : setShowHist(true))}
						disabled={tickers.length < 2 || histQ.isFetching}
					>
						{histQ.isFetching ? (
							<Loader2 className="h-4 w-4 animate-spin" />
						) : (
							<RefreshCw className="h-4 w-4" />
						)}
						Show historical
					</Button>
				</div>
				{histQ.data && (
					<p className="mt-2 text-xs text-muted-foreground">
						Historical via {histQ.data.provider} ({histQ.data.history_days}d). Condition number{" "}
						<span
							className={cn(
								"font-medium",
								histQ.data.condition == null || histQ.data.condition > 100
									? "text-destructive"
									: "text-foreground",
							)}
						>
							{histQ.data.condition ?? "∞ (singular)"}
						</span>
						{(histQ.data.condition == null || histQ.data.condition > 100) &&
							" — collinear, weights unstable"}
						{histQ.data.uncorrelated.length > 0 &&
							` · no usable history: ${histQ.data.uncorrelated.join(", ")}`}
						.
					</p>
				)}
				{histQ.isError && (
					<p className="mt-2 text-xs text-destructive">
						Failed to load historical correlations.
					</p>
				)}
			</CardHeader>
			<CardContent className="space-y-4">
				{tickers.length < 2 ? (
					<p className="text-sm text-muted-foreground">
						Add at least two underlyings to override pairwise correlations.
					</p>
				) : (
					<div className="overflow-auto">
						<table className="border-separate border-spacing-0 text-xs">
							<thead>
								<tr>
									<th className="sticky left-0 z-10 bg-background" />
									{tickers.map((t) => (
										<th
											key={t}
											className="min-w-[64px] px-2 py-1 text-center font-medium"
										>
											{t}
										</th>
									))}
								</tr>
							</thead>
							<tbody>
								{tickers.map((row, i) => (
									<tr key={row}>
										<th className="sticky left-0 z-10 bg-background px-2 py-1 text-right font-medium">
											{row}
										</th>
										{tickers.map((col, j) => {
											if (i === j) {
												return (
													<td
														key={col}
														className="border bg-muted/40 px-2 py-1 text-center text-muted-foreground"
													>
														1.00
													</td>
												)
											}
											if (j < i) {
												const rho = map.get(pairKey(row, col))
												const hist = histMap.get(pairKey(row, col))
												return (
													<td key={col} className="border px-2 py-1 text-center">
														{rho != null ? (
															<span className="font-medium text-foreground">{rho.toFixed(2)}</span>
														) : hist != null ? (
															<span className="text-muted-foreground/50">{hist.toFixed(2)}</span>
														) : (
															<span className="text-muted-foreground">·</span>
														)}
													</td>
												)
											}
											const rho = map.get(pairKey(row, col))
											const hist = histMap.get(pairKey(row, col))
											return (
												<td key={col} className="border p-0">
													<input
														type="number"
														step={0.05}
														min={-1}
														max={1}
														value={rho ?? ""}
														placeholder={hist != null ? hist.toFixed(2) : "·"}
														onChange={(e) => {
															const raw = e.target.value
															if (raw === "") return setCell(row, col, null)
															const n = Number(raw)
															if (n < -1 || n > 1) return
															setCell(row, col, n)
														}}
														className={cn(
															"h-7 w-full border-0 bg-transparent px-1 text-center text-xs tabular-nums placeholder:text-muted-foreground/40 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
															rho != null && "font-medium text-foreground",
														)}
													/>
												</td>
											)
										})}
									</tr>
								))}
							</tbody>
						</table>
					</div>
				)}

				{staleOverrides.length > 0 && (
					<div className="rounded-md border border-warning/50 bg-warning-bg/60 p-3 text-xs">
						<div className="font-medium">
							{staleOverrides.length} override
							{staleOverrides.length > 1 ? "s" : ""} reference unknown tickers
						</div>
						<ul className="mt-1 space-y-0.5 text-muted-foreground">
							{staleOverrides.map((o, i) => (
								<li key={i}>
									{o.pair[0]} ↔ {o.pair[1]}: {o.rho.toFixed(2)}{" "}
									<button
										onClick={() =>
											onChange(
												overrides.filter(
													(x) =>
														pairKey(x.pair[0], x.pair[1]) !==
														pairKey(o.pair[0], o.pair[1]),
												),
											)
										}
										className="text-destructive hover:underline"
									>
										remove
									</button>
								</li>
							))}
						</ul>
					</div>
				)}
			</CardContent>
		</Card>
	)
}

// --- Helpers ----------------------------------------------------------------

function NumberField({
	label,
	value,
	onChange,
	step = 1,
	integer = false,
}: {
	label: string
	value: number | null
	onChange: (v: number | null) => void
	step?: number
	integer?: boolean
}) {
	return (
		<div className="space-y-1.5">
			<Label>{label}</Label>
			<Input
				type="number"
				step={integer ? 1 : step}
				value={value ?? ""}
				onChange={(e) => {
					const raw = e.target.value
					if (raw === "") return onChange(null)
					const n = integer ? parseInt(raw, 10) : Number(raw)
					onChange(Number.isFinite(n) ? n : null)
				}}
				className="tabular-nums"
			/>
		</div>
	)
}

// Probability input shown/edited as a percentage (stores the 0–1 fraction).
// Keeps local text while focused so typing isn't fought by the fraction
// round-trip (0.05 ⇄ "5", not "5.0000000001").
function PercentInput({
	value,
	onChange,
	className,
}: {
	value: number
	onChange: (v: number) => void
	className?: string
}) {
	const [text, setText] = useState<string | null>(null)
	return (
		<div className="relative">
			<Input
				type="text"
				inputMode="decimal"
				value={text ?? pctText(value)}
				onFocus={() => setText(pctText(value))}
				onBlur={() => setText(null)}
				onChange={(e) => {
					const raw = e.target.value
					setText(raw)
					if (raw.trim() === "") return onChange(0)
					const n = Number(raw)
					if (Number.isFinite(n)) onChange(n / 100)
				}}
				className={cn("pr-7 text-right tabular-nums", className)}
			/>
			<span className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-sm text-muted-foreground">
				%
			</span>
		</div>
	)
}

function pctText(p: number): string {
	if (!Number.isFinite(p)) return ""
	// p·100 trimmed of float noise (4 decimal places of a percent).
	return String(Math.round(p * 1e6) / 1e4)
}

// Inline Σp indicator: green when the block totals ~100% (within backend
// slack), red with the requirement otherwise.
function ProbSum({
	items,
	className,
}: {
	items: { p: number }[]
	className?: string
}) {
	if (items.length === 0) {
		return (
			<div className={cn("text-muted-foreground", className)}>No scenarios yet</div>
		)
	}
	const sum = items.reduce((acc, x) => acc + (x.p || 0), 0)
	const ok = Math.abs(sum - 1) <= PROB_SLACK
	return (
		<div className={cn(ok ? "text-positive" : "text-destructive", className)}>
			Σp = {fmtPct(sum)}
			{!ok && " — must total 100%"}
		</div>
	)
}

function MomentStat({
	label,
	value,
	title,
}: {
	label: string
	value: string
	title?: string
}) {
	return (
		<div className="text-sm" title={title}>
			<span className="text-muted-foreground">{label} </span>
			<span className="font-medium tabular-nums">{value}</span>
		</div>
	)
}

// Whole calendar days from today (local midnight) to an ISO yyyy-mm-dd date;
// null if unparseable.
function daysUntil(iso: string): number | null {
	const d = new Date(`${iso}T00:00:00`)
	if (Number.isNaN(d.getTime())) return null
	const today = new Date()
	today.setHours(0, 0, 0, 0)
	return Math.round((d.getTime() - today.getTime()) / 86_400_000)
}

function deepClone<T>(v: T): T {
	return JSON.parse(JSON.stringify(v))
}

// Mirrors GlobalConfig.effective_distribution: explicit setting wins; the
// legacy higher_moment_matching flag (when set) maps to cornish_fisher/normal;
// otherwise the default is johnson.
function effectiveDistribution(v: ViewsFile): ViewDistribution {
	if (v.view_distribution) return v.view_distribution
	if (v.higher_moment_matching != null)
		return v.higher_moment_matching ? "cornish_fisher" : "normal"
	return "johnson"
}

const PROB_SLACK = 0.05
const PROB_EPS = 1e-9

function sumP(items: { p: number }[]): number {
	return items.reduce((acc, x) => acc + (x.p || 0), 0)
}

// The probability blocks that must each sum to ~100% for one underlying.
// Single source of truth for both the sidebar indicator and the save guard, so
// the two can never disagree about where a view type keeps its scenarios.
function underlyingBlocks(u: Underlying): { p: number }[][] {
	const blocks: { p: number }[][] = []
	// Continuous and event views both keep their price scenarios in `scenarios`.
	if ((u.view_type === "continuous" || u.view_type === "event") && u.scenarios)
		blocks.push(u.scenarios)
	if (u.view_type === "composite") {
		if (u.continuous?.scenarios) blocks.push(u.continuous.scenarios)
		for (const ev of u.events ?? []) blocks.push(ev.scenarios)
	}
	return blocks
}

// Per-underlying Σp check for the sidebar indicator.
function underlyingProbsValid(u: Underlying): boolean {
	return underlyingBlocks(u).every(
		(b) => b.length === 0 || Math.abs(sumP(b) - 1) <= PROB_SLACK + PROB_EPS,
	)
}

function probsInBlocks(v: ViewsFile): { p: number }[][] {
	return v.underlyings.flatMap(underlyingBlocks)
}

// First reason the draft would be rejected on save, or null if it's valid.
// Mirrors the backend's structural + probability constraints so an incomplete
// view (e.g. a composite with no events) is blocked with a clear message
// instead of a raw 422.
function validationError(v: ViewsFile): string | null {
	for (const u of v.underlyings) {
		const t = u.ticker || "(unnamed)"
		if (u.view_type === "continuous" || u.view_type === "event") {
			if (!u.view_horizon)
				return `${t}: set the ${u.view_type === "event" ? "event date" : "view horizon"}`
			if (!u.scenarios || u.scenarios.length === 0)
				return `${t}: add at least one scenario`
			const err = scenarioListError(t, u.scenarios)
			if (err) return err
		}
		if (u.view_type === "composite") {
			if (!u.continuous?.view_horizon) return `${t}: set the baseline horizon`
			if (!u.continuous.scenarios || u.continuous.scenarios.length === 0)
				return `${t}: add a baseline scenario`
			const berr = scenarioListError(t, u.continuous.scenarios)
			if (berr) return berr
			if (!u.events || u.events.length === 0) return `${t}: add at least one event`
			for (const ev of u.events) {
				if (!ev.date) return `${t}: set each event's date`
				if (!ev.scenarios || ev.scenarios.length === 0)
					return `${t}: add scenarios to event "${ev.name || "?"}"`
				const eerr = probListError(t, ev.scenarios)
				if (eerr) return eerr
			}
		}
	}
	return null
}

function scenarioListError(ticker: string, scenarios: Scenario[]): string | null {
	for (const s of scenarios) {
		if (!(s.price > 0)) return `${ticker}: each price must be greater than 0`
	}
	return probListError(ticker, scenarios)
}

function probListError(ticker: string, items: { p: number }[]): string | null {
	for (const it of items) {
		if (!(it.p > 0 && it.p <= 1))
			return `${ticker}: each probability must be between 0% and 100%`
	}
	if (Math.abs(sumP(items) - 1) > PROB_SLACK + PROB_EPS)
		return `${ticker}: scenario probabilities must total 100%`
	return null
}

function countRenormalizations(v: ViewsFile): number {
	// Count blocks where the server will renormalize (within slack, not exact).
	return probsInBlocks(v).filter((b) => {
		if (b.length === 0) return false
		const d = Math.abs(sumP(b) - 1)
		return d > PROB_EPS && d <= PROB_SLACK
	}).length
}
