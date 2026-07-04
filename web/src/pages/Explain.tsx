import { useMemo } from "react"
import { useQuery } from "@tanstack/react-query"
import { useSearchParams } from "react-router-dom"
import { AlertCircle, Loader2 } from "lucide-react"

import { api, type EventExplain, type ExplainResponse } from "@/lib/api"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { PageHeader } from "@/components/page-header"
import { StatCard } from "@/components/stat-card"
import { Label } from "@/components/ui/label"
import {
	Select,
	SelectContent,
	SelectItem,
	SelectTrigger,
	SelectValue,
} from "@/components/ui/select"
import { Separator } from "@/components/ui/separator"
import {
	Table,
	TableBody,
	TableCell,
	TableHead,
	TableHeader,
	TableRow,
} from "@/components/ui/table"
import { cn, fmtMoney, fmtNumber, fmtPct } from "@/lib/utils"

export function Explain() {
	const [params, setParams] = useSearchParams()
	const ticker = params.get("ticker") ?? ""

	const views = useQuery({ queryKey: ["views"], queryFn: api.getViews })
	const tickers = useMemo(
		() => (views.data?.underlyings ?? []).map((u) => u.ticker),
		[views.data],
	)

	function selectTicker(t: string) {
		setParams(t ? { ticker: t } : {})
	}

	const exp = useQuery({
		queryKey: ["explain", ticker],
		queryFn: () => api.explain(ticker),
		enabled: !!ticker,
	})

	return (
		<div className="space-y-6">
			<PageHeader
				title="Explain"
				description={
					<>
						Scenario → log-return → view-horizon (μ, σ) → time-scaled rebalance moments.
						Mirror of <code className="rounded bg-muted px-1.5">kellyfolio portfolio explain</code>.
					</>
				}
			/>

			<Card>
				<CardHeader>
					<CardTitle>Underlying</CardTitle>
				</CardHeader>
				<CardContent>
					<div className="max-w-xs space-y-1.5">
						<Label>Ticker</Label>
						<Select value={ticker} onValueChange={selectTicker}>
							<SelectTrigger>
								<SelectValue placeholder="Pick an underlying…" />
							</SelectTrigger>
							<SelectContent>
								{tickers.map((t) => (
									<SelectItem key={t} value={t}>
										{t}
									</SelectItem>
								))}
							</SelectContent>
						</Select>
					</div>
				</CardContent>
			</Card>

			{ticker && exp.isLoading && (
				<div className="flex items-center text-muted-foreground">
					<Loader2 className="mr-2 h-4 w-4 animate-spin" /> Computing…
				</div>
			)}
			{ticker && exp.error && (
				<Card className="border-destructive/50">
					<CardHeader className="flex flex-row items-center gap-2 space-y-0">
						<AlertCircle className="h-4 w-4 text-destructive" />
						<CardTitle className="text-destructive">Failed to load</CardTitle>
					</CardHeader>
					<CardContent className="text-sm text-destructive">
						{(exp.error as Error).message}
					</CardContent>
				</Card>
			)}
			{exp.data && <ExplainBody data={exp.data} />}
		</div>
	)
}

function ExplainBody({ data }: { data: ExplainResponse }) {
	return (
		<div className="space-y-6">
			<div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
				<StatCard label="As of" value={data.as_of} />
				<StatCard label="Rebalance horizon" value={`${data.rebalance_horizon_days}d`} />
				<StatCard
					label="Spot"
					value={data.spot != null ? fmtNumber(data.spot) : "—"}
					hint={spotSourceLabel(data.spot_source)}
					tone={data.spot == null ? "warning" : "default"}
				/>
				<StatCard label="View type" value={data.view_type ?? "—"} />
			</div>

			{data.notes.length > 0 && (
				<Card className="border-warning/50 bg-warning-bg/60">
					<CardContent className="space-y-1 py-4 text-sm">
						{data.notes.map((n, i) => (
							<div key={i} className="flex gap-2">
								<span className="select-none text-warning">•</span>
								<span>{n}</span>
							</div>
						))}
					</CardContent>
				</Card>
			)}

			{data.continuous && <ContinuousBlock data={data.continuous} t_rebal={data.rebalance_horizon_days} />}

			{data.events && data.events.length > 0 && (
				<Card>
					<CardHeader>
						<CardTitle>Events</CardTitle>
					</CardHeader>
					<CardContent className="space-y-4">
						{data.events.map((ev, i) => (
							<EventBlock key={i} data={ev} />
						))}
					</CardContent>
				</Card>
			)}

			{data.positions.length > 0 && (
				<Card>
					<CardHeader>
						<CardTitle>Current positions ({data.positions.length})</CardTitle>
					</CardHeader>
					<CardContent>
						<Table>
							<TableHeader>
								<TableRow>
									<TableHead>Position</TableHead>
									<TableHead>Kind</TableHead>
									<TableHead className="text-right">Value (base)</TableHead>
									<TableHead className="text-right">% NAV</TableHead>
								</TableRow>
							</TableHeader>
							<TableBody>
								{data.positions.map((p) => (
									<TableRow key={p.id}>
										<TableCell>
											<div className="font-mono text-xs">{p.id}</div>
											<div className="text-xs text-muted-foreground">{p.description}</div>
										</TableCell>
										<TableCell>
											<Badge variant="outline">{p.kind}</Badge>
										</TableCell>
										<TableCell className="text-right tabular-nums">
											{fmtMoney(p.value_base)}
										</TableCell>
										<TableCell className="text-right tabular-nums">
											{fmtNumber(p.nav_pct)}%
										</TableCell>
									</TableRow>
								))}
							</TableBody>
						</Table>
					</CardContent>
				</Card>
			)}
		</div>
	)
}

function ContinuousBlock({
	data,
	t_rebal,
}: {
	data: NonNullable<ExplainResponse["continuous"]>
	t_rebal: number
}) {
	return (
		<Card>
			<CardHeader>
				<CardTitle>
					Continuous view <span className="text-sm font-normal text-muted-foreground">→ {data.view_horizon} ({data.view_days}d)</span>
				</CardTitle>
			</CardHeader>
			<CardContent className="space-y-4">
				<Table>
					<TableHeader>
						<TableRow>
							<TableHead>Scenario</TableHead>
							<TableHead className="text-right">p</TableHead>
							<TableHead className="text-right">Price</TableHead>
							<TableHead className="text-right">log(price/spot)</TableHead>
						</TableRow>
					</TableHeader>
					<TableBody>
						{data.scenarios.map((s, i) => (
							<TableRow key={i}>
								<TableCell>{s.name ?? "—"}</TableCell>
								<TableCell className="text-right tabular-nums">{s.p.toFixed(2)}</TableCell>
								<TableCell className="text-right tabular-nums">{fmtNumber(s.price)}</TableCell>
								<TableCell className={cn(
									"text-right tabular-nums",
									s.log_return > 0 ? "text-positive" : s.log_return < 0 ? "text-negative" : "",
								)}>
									{fmtPct(s.log_return)}
								</TableCell>
							</TableRow>
						))}
					</TableBody>
				</Table>

				<Separator />

				<div className="grid gap-4 md:grid-cols-2">
					<MomentBlock
						title={`View horizon (${data.view_days}d)`}
						mu={data.mu_view}
						sigma={data.sigma_view}
					/>
					<MomentBlock
						title={`Scaled to rebalance (${t_rebal}d)`}
						mu={data.mu_rebal}
						sigma={data.sigma_rebal}
						hint={`× ${(t_rebal / data.view_days).toFixed(3)}`}
					/>
				</div>
			</CardContent>
		</Card>
	)
}

function EventBlock({ data }: { data: EventExplain }) {
	return (
		<div className="rounded-lg border p-4 space-y-3">
			<div className="flex items-center justify-between">
				<div>
					<div className="font-medium">{data.name}</div>
					<div className="text-xs text-muted-foreground">
						{data.date} · T-{data.days_to_event}d
					</div>
				</div>
				<Badge variant={data.in_window ? "default" : "outline"}>
					{data.in_window ? "in rebalance window" : "outside window"}
				</Badge>
			</div>

			<Table>
				<TableHeader>
					<TableRow>
						<TableHead>Scenario</TableHead>
						<TableHead className="text-right">p</TableHead>
						<TableHead className="text-right">Shock %</TableHead>
						<TableHead className="text-right">log(1+shock)</TableHead>
					</TableRow>
				</TableHeader>
				<TableBody>
					{data.scenarios.map((s, i) => (
						<TableRow key={i}>
							<TableCell>{s.name ?? "—"}</TableCell>
							<TableCell className="text-right tabular-nums">{s.p.toFixed(2)}</TableCell>
							<TableCell className="text-right tabular-nums">{s.shock_pct.toFixed(2)}</TableCell>
							<TableCell className={cn(
								"text-right tabular-nums",
								s.log_return > 0 ? "text-positive" : s.log_return < 0 ? "text-negative" : "",
							)}>
								{fmtPct(s.log_return)}
							</TableCell>
						</TableRow>
					))}
				</TableBody>
			</Table>

			<MomentBlock title="Event moments" mu={data.mu_event} sigma={data.sigma_event} compact />
		</div>
	)
}

function MomentBlock({
	title,
	mu,
	sigma,
	hint,
	compact = false,
}: {
	title: string
	mu: number
	sigma: number
	hint?: string
	compact?: boolean
}) {
	return (
		<div className={cn("rounded-md border p-3", compact && "p-2 text-sm")}>
			<div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
				{title}
				{hint && <span className="ml-2 normal-case opacity-70">{hint}</span>}
			</div>
			<div className="mt-2 flex gap-6 tabular-nums">
				<div>
					<div className="text-xs text-muted-foreground">μ</div>
					<div className={cn(compact ? "text-base" : "text-xl", "font-semibold")}>
						{fmtPct(mu)}
					</div>
				</div>
				<div>
					<div className="text-xs text-muted-foreground">σ</div>
					<div className={cn(compact ? "text-base" : "text-xl", "font-semibold")}>
						{fmtPct(sigma)}
					</div>
				</div>
				{!compact && sigma > 0 && (
					<div>
						<div className="text-xs text-muted-foreground">μ/σ²</div>
						<div className="text-xl font-semibold">{(mu / (sigma * sigma)).toFixed(2)}</div>
					</div>
				)}
			</div>
		</div>
	)
}


function spotSourceLabel(src: ExplainResponse["spot_source"]): string {
	switch (src) {
		case "stock_position": return "from stock leg"
		case "view": return "from views.yaml"
		case "unavailable": return "missing — fill current_price in views.yaml"
	}
}
