import { useMemo, useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
	type ColumnDef,
	getCoreRowModel,
	getSortedRowModel,
	useReactTable,
} from "@tanstack/react-table"
import { Link, useNavigate, useParams } from "react-router-dom"
import { AlertCircle, AlertTriangle, ArrowLeft, History, Loader2, Play } from "lucide-react"
import { toast } from "sonner"

import {
	api,
	type AllocationRow,
	type RunDetail as RunDetailT,
	type RunStatus,
	type StartRunRequest,
} from "@/lib/api"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
	Select,
	SelectContent,
	SelectItem,
	SelectTrigger,
	SelectValue,
} from "@/components/ui/select"
import {
	Table,
	TableBody,
	TableCell,
	TableHead,
	TableHeader,
	TableRow,
} from "@/components/ui/table"
import { EmptyState } from "@/components/empty-state"
import { PageHeader } from "@/components/page-header"
import { SortableTable } from "@/components/sortable-table"
import { StatCard } from "@/components/stat-card"
import { cn, fmtMoney, fmtNumber, fmtPct, fmtPctN, fmtSignedPctN, signClass } from "@/lib/utils"

// ---------------------------------------------------------------- Run list

export function Runs() {
	const qc = useQueryClient()
	const navigate = useNavigate()
	const { data, error } = useQuery({
		queryKey: ["runs"],
		queryFn: api.listRuns,
		refetchInterval: (q) => {
			const rows = q.state.data ?? []
			return rows.some((r) => r.status === "pending" || r.status === "running")
				? 1000
				: false
		},
	})

	const [params, setParams] = useState<StartRunRequest>({
		n_paths: 10_000,
		seed: 0,
		provider_pref: "auto",
	})

	const start = useMutation({
		mutationFn: api.startRun,
		onSuccess: ({ run_id }) => {
			toast.success(`Run ${run_id} started`)
			qc.invalidateQueries({ queryKey: ["runs"] })
			navigate(`/runs/${run_id}`)
		},
		onError: (err) => toast.error(`Start failed: ${(err as Error).message}`),
	})

	return (
		<div className="space-y-6">
			<PageHeader
				title="Runs"
				description="Trigger optimizations and browse past results."
			/>

			<Card>
				<CardHeader>
					<CardTitle>New run</CardTitle>
				</CardHeader>
				<CardContent>
					<div className="grid items-end gap-4 md:grid-cols-[1fr_1fr_1fr_auto]">
						<div className="space-y-1.5">
							<Label>Paths</Label>
							<Input
								type="number"
								step={1000}
								value={params.n_paths ?? 10_000}
								onChange={(e) =>
									setParams({ ...params, n_paths: Number(e.target.value) })
								}
								className="tabular-nums"
							/>
						</div>
						<div className="space-y-1.5">
							<Label>Seed</Label>
							<Input
								type="number"
								step={1}
								value={params.seed ?? 0}
								onChange={(e) =>
									setParams({ ...params, seed: Number(e.target.value) })
								}
								className="tabular-nums"
							/>
						</div>
						<div className="space-y-1.5">
							<Label>Provider</Label>
							<Select
								value={params.provider_pref ?? "auto"}
								onValueChange={(v) =>
									setParams({
										...params,
										provider_pref: v as StartRunRequest["provider_pref"],
									})
								}
							>
								<SelectTrigger>
									<SelectValue />
								</SelectTrigger>
								<SelectContent>
									<SelectItem value="auto">auto (try IBKR → yfinance)</SelectItem>
									<SelectItem value="ibkr">ibkr (TWS)</SelectItem>
									<SelectItem value="yfinance">yfinance</SelectItem>
								</SelectContent>
							</Select>
						</div>
						<Button
							onClick={() => start.mutate(params)}
							disabled={start.isPending}
							className="md:w-40"
						>
							{start.isPending ? <Loader2 className="animate-spin" /> : <Play />}
							Start run
						</Button>
					</div>
				</CardContent>
			</Card>

			<Card>
				<CardHeader>
					<CardTitle>History</CardTitle>
				</CardHeader>
				<CardContent>
					{error ? (
						<ErrorBlock title="Failed to load runs" detail={(error as Error).message} />
					) : (
						<Table>
							<TableHeader>
								<TableRow>
									<TableHead>Run</TableHead>
									<TableHead>Status</TableHead>
									<TableHead>Started</TableHead>
									<TableHead>Provider</TableHead>
									<TableHead className="text-right">Paths</TableHead>
									<TableHead className="text-right">Gross</TableHead>
									<TableHead className="text-right">E[log growth]</TableHead>
								</TableRow>
							</TableHeader>
							<TableBody>
								{(data ?? []).map((r) => (
									<TableRow
										key={r.run_id}
										className="cursor-pointer"
										onClick={() => navigate(`/runs/${r.run_id}`)}
									>
										<TableCell>
											<Link to={`/runs/${r.run_id}`} className="font-mono text-xs">
												{r.run_id}
											</Link>
										</TableCell>
										<TableCell>
											<StatusBadge status={r.status} />
										</TableCell>
										<TableCell className="text-xs text-muted-foreground">
											{formatTs(r.created_at)}
										</TableCell>
										<TableCell className="text-xs text-muted-foreground">
											{r.provider ?? "-"}
										</TableCell>
										<TableCell className="text-right tabular-nums">
											{fmtNumber(r.n_paths)}
										</TableCell>
										<TableCell className="text-right tabular-nums">
											{r.gross_leverage != null ? fmtPct(r.gross_leverage) : "-"}
										</TableCell>
										<TableCell className="text-right tabular-nums">
											{r.expected_growth != null ? fmtPct(r.expected_growth) : "-"}
										</TableCell>
									</TableRow>
								))}
								{(data ?? []).length === 0 && (
									<TableRow className="hover:bg-transparent">
										<TableCell colSpan={7} className="p-0 pt-2">
											<EmptyState
												icon={History}
												title="No runs yet"
												body="Write your views, then start your first optimization above — results and reports are kept here."
											/>
										</TableCell>
									</TableRow>
								)}
							</TableBody>
						</Table>
					)}
				</CardContent>
			</Card>
		</div>
	)
}

// ---------------------------------------------------------------- Run detail

export function RunDetail() {
	const { runId } = useParams<{ runId: string }>()
	const { data, error } = useQuery({
		queryKey: ["run", runId],
		queryFn: () => api.getRun(runId!),
		enabled: !!runId,
		refetchInterval: (q) => {
			const r = q.state.data
			return r && (r.status === "pending" || r.status === "running") ? 1000 : false
		},
	})

	if (error) {
		return <ErrorBlock title="Failed to load run" detail={(error as Error).message} />
	}
	if (!data) {
		return (
			<div className="flex h-64 items-center justify-center text-muted-foreground">
				<Loader2 className="mr-2 h-4 w-4 animate-spin" /> Loading run…
			</div>
		)
	}

	return (
		<div className="space-y-6">
			<div className="flex items-center justify-between">
				<div className="space-y-1">
					<div className="flex items-center gap-3">
						<Button variant="ghost" size="sm" asChild>
							<Link to="/runs">
								<ArrowLeft /> Back
							</Link>
						</Button>
						<h2 className="font-mono text-lg">{data.run_id}</h2>
						<StatusBadge status={data.status} />
					</div>
					<p className="text-xs text-muted-foreground">
						Started {formatTs(data.created_at)} · {data.params.n_paths.toLocaleString()} paths · seed {data.params.seed} · {data.provider ?? data.params.provider_pref}
					</p>
				</div>
			</div>

			{data.status === "running" && (
				<Card className="border-primary/30">
					<CardContent className="flex items-center gap-3 py-4">
						<Loader2 className="h-4 w-4 animate-spin" />
						<span className="text-sm">Running optimization…</span>
					</CardContent>
				</Card>
			)}

			{data.status === "failed" && (
				<ErrorBlock title={data.error ?? "Run failed"} detail={data.traceback ?? ""} />
			)}

			{data.status === "completed" && data.result && (
				<CompletedRun data={data} />
			)}
		</div>
	)
}

function CompletedRun({ data }: { data: RunDetailT }) {
	const r = data.result!
	const baseCcy = r.base_currency ?? "USD"
	const horizonDays = Number(r.cfg?.rebalance_horizon_days) || 90
	return (
		<div className="space-y-6">
			<div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
				<StatCard
					label="Expected log growth"
					value={fmtSignedPctN(r.expected_growth)}
					tone={
						r.expected_growth == null
							? "default"
							: r.expected_growth > 0
								? "positive"
								: r.expected_growth < 0
									? "negative"
									: "default"
					}
					hint="at fractional-Kelly weights"
				/>
				<StatCard
					label="Gross leverage (target)"
					value={r.gross_leverage_target == null ? "—" : `${r.gross_leverage_target.toFixed(2)}x`}
					hint={`cap ${(Number(r.cfg?.max_leverage) || 0).toFixed(2)}x`}
				/>
				<StatCard label="Port. mean / stdev" value={`${fmtPctN(r.port_mean)} / ${fmtPctN(r.port_std)}`} />
				<StatCard
					label="5% VaR / worst"
					value={`${fmtPctN(r.port_var_5)} / ${fmtPctN(r.port_worst)}`}
					tone={r.port_var_5 != null && r.port_var_5 < 0 ? "negative" : "default"}
					hint={`over ${horizonDays}d`}
				/>
				<StatCard
					label="Correlation cond."
					value={r.corr_condition != null ? fmtNumber(Math.round(r.corr_condition)) : "—"}
					tone={r.corr_condition != null && r.corr_condition > 100 ? "warning" : "default"}
					hint={
						r.corr_condition != null && r.corr_condition > 100
							? "collinear — weights unstable"
							: "well-conditioned"
					}
				/>
			</div>

			<Card>
				<CardHeader>
					<CardTitle>Allocation</CardTitle>
					<p className="text-xs text-muted-foreground">
						<span className="font-medium">Impl μ</span> = expected return your current weight implies (Black-Litterman reverse).
						Impl &gt; E[μ] ⇒ overweight vs view (trim); Impl &lt; E[μ] ⇒ room to add.
					</p>
				</CardHeader>
				<CardContent>
					<AllocationTable rows={r.rows} baseCcy={baseCcy} horizonDays={horizonDays} />
				</CardContent>
			</Card>

			{r.notes.length > 0 && (
				<Card className="border-warning/50 bg-warning-bg/60">
					<CardHeader className="pb-2">
						<CardTitle className="flex items-center gap-2 text-sm">
							<AlertTriangle className="h-4 w-4 text-warning" />
							Notes from the engine
						</CardTitle>
					</CardHeader>
					<CardContent>
						<ul className="space-y-1.5 text-sm">
							{r.notes.map((n, i) => (
								<li key={i} className="flex gap-2">
									<span className="select-none text-warning">•</span>
									<span>{n}</span>
								</li>
							))}
						</ul>
					</CardContent>
				</Card>
			)}

			{data.report && (
				<Card>
					<CardHeader>
						<CardTitle>Plain-text report</CardTitle>
					</CardHeader>
					<CardContent>
						<pre className="overflow-auto rounded-md bg-muted p-4 text-xs leading-snug">
							{data.report}
						</pre>
					</CardContent>
				</Card>
			)}
		</div>
	)
}

// ---------------------------------------------------------------- allocation table

function AllocationTable({
	rows,
	baseCcy,
	horizonDays,
}: {
	rows: AllocationRow[]
	baseCcy: string
	horizonDays: number
}) {
	const columns = useMemo<ColumnDef<AllocationRow>[]>(
		() => [
			{
				accessorKey: "id",
				header: "Position",
				cell: ({ row }) => (
					<div className="font-medium">
						<div>{row.original.id}</div>
						<div className="text-xs text-muted-foreground">{row.original.kind}</div>
					</div>
				),
			},
			{
				accessorKey: "mode",
				header: "Mode",
				cell: ({ getValue }) => (
					<Badge variant="outline" className="text-[10px]">{getValue<string>()}</Badge>
				),
			},
			{
				accessorKey: "current_weight",
				header: "Current",
				meta: { align: "right" },
				cell: ({ getValue }) => (
					<span className="tabular-nums">{fmtPct(getValue<number>())}</span>
				),
			},
			{
				accessorKey: "target_weight",
				header: "Target",
				meta: { align: "right" },
				cell: ({ getValue }) => (
					<span className="tabular-nums font-medium">{fmtPct(getValue<number>())}</span>
				),
			},
			{
				accessorKey: "target_value_base",
				header: "Target $",
				meta: { align: "right" },
				cell: ({ getValue }) => (
					<span className="tabular-nums font-medium">
						{fmtMoney(getValue<number>(), baseCcy)}
					</span>
				),
			},
			{
				id: "target_qty",
				accessorFn: (r) => r.target_qty ?? undefined,
				header: "Target Qty",
				meta: { align: "right" },
				cell: ({ row }) => (
					<span className="tabular-nums">
						{row.original.target_qty != null
							? fmtNumber(Math.round(row.original.target_qty))
							: "—"}
					</span>
				),
			},
			{
				id: "trade",
				accessorFn: (r) => r.target_value_base - r.value_base,
				header: "Trade",
				meta: { align: "right" },
				cell: ({ getValue }) => {
					const trade = getValue<number>()
					return (
						<span className={cn("tabular-nums", signClass(trade, 1))}>
							{Math.abs(trade) < 1 ? "—" : fmtMoney(trade, baseCcy)}
						</span>
					)
				},
			},
			{
				id: "mu",
				accessorFn: (r) => r.mu ?? undefined,
				header: "E[μ]",
				meta: { align: "right" },
				cell: ({ row }) => (
					<span className="tabular-nums">
						{row.original.mu != null ? fmtPct(row.original.mu) : "—"}
					</span>
				),
			},
			{
				id: "implied_return",
				accessorFn: (r) => r.implied_return ?? undefined,
				header: "Impl μ",
				meta: { align: "right" },
				cell: ({ row }) => {
					const { implied_return, mu } = row.original
					const implCls =
						implied_return != null && mu != null
							? implied_return > mu
								? "text-negative"
								: implied_return < mu
									? "text-positive"
									: ""
							: ""
					return (
						<span
							className={cn("tabular-nums", implCls)}
							title="Return implied by current weight"
						>
							{implied_return != null ? fmtPct(implied_return) : "—"}
						</span>
					)
				},
			},
			{
				id: "sigma",
				accessorFn: (r) => r.sigma ?? undefined,
				header: `σ ${horizonDays}d`,
				meta: { align: "right" },
				cell: ({ row }) => (
					<span className="tabular-nums">
						{row.original.sigma != null ? fmtPct(row.original.sigma) : "—"}
					</span>
				),
			},
			{
				id: "view_vol",
				accessorFn: (r) => r.view_vol ?? undefined,
				header: "View vol",
				meta: { align: "right" },
				cell: ({ row }) => (
					<span className="tabular-nums text-muted-foreground">
						{row.original.view_vol != null ? fmtPct(row.original.view_vol) : "—"}
					</span>
				),
			},
			{
				id: "implied_vol",
				accessorFn: (r) => r.implied_vol ?? undefined,
				header: "IV",
				meta: { align: "right" },
				cell: ({ row }) => {
					const { implied_vol, view_vol } = row.original
					// IV vs your view's vol: IV higher = option prices in more vol than
					// you expect (expensive); lower = cheap.
					const ivCls =
						implied_vol != null && view_vol != null
							? implied_vol > view_vol
								? "text-negative"
								: "text-positive"
							: ""
					return (
						<span
							className={cn("tabular-nums", ivCls)}
							title="Market IV vs your view vol (both annualized): red = option prices in more vol than your view (expensive)"
						>
							{implied_vol != null ? fmtPct(implied_vol) : "—"}
						</span>
					)
				},
			},
			{
				id: "delta",
				accessorFn: (r) => r.delta ?? undefined,
				header: "Δ",
				meta: { align: "right" },
				cell: ({ row }) => (
					<span className="tabular-nums">
						{row.original.delta != null ? row.original.delta.toFixed(2) : "—"}
					</span>
				),
			},
		],
		[baseCcy, horizonDays],
	)

	const table = useReactTable({
		data: rows,
		columns,
		getCoreRowModel: getCoreRowModel(),
		getSortedRowModel: getSortedRowModel(),
		initialState: { sorting: [{ id: "id", desc: false }] },
	})

	return <SortableTable table={table} />
}

// ---------------------------------------------------------------- bits

function StatusBadge({ status }: { status: RunStatus }) {
	// Outline chip + semantic dot; running gets a live spinner.
	const dot: Record<RunStatus, string> = {
		pending: "bg-muted-foreground",
		running: "bg-primary",
		completed: "bg-positive",
		failed: "bg-negative",
	}
	return (
		<Badge variant="outline" className="gap-1.5 font-normal">
			{status === "running" ? (
				<Loader2 className="h-2.5 w-2.5 animate-spin text-primary" />
			) : (
				<span className={cn("h-1.5 w-1.5 rounded-full", dot[status])} />
			)}
			{status}
		</Badge>
	)
}

function ErrorBlock({ title, detail }: { title: string; detail: string }) {
	return (
		<Card className="border-destructive/50">
			<CardHeader className="flex flex-row items-center gap-2 space-y-0">
				<AlertCircle className="h-4 w-4 text-destructive" />
				<CardTitle className="text-destructive">{title}</CardTitle>
			</CardHeader>
			<CardContent>
				<pre className="overflow-auto whitespace-pre-wrap text-xs text-destructive">{detail}</pre>
			</CardContent>
		</Card>
	)
}

function formatTs(iso: string): string {
	try {
		return new Date(iso).toLocaleString()
	} catch {
		return iso
	}
}

