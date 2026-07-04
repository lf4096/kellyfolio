import { useMemo } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
	type ColumnDef,
	getCoreRowModel,
	getSortedRowModel,
	useReactTable,
} from "@tanstack/react-table"
import { Link } from "react-router-dom"
import { AlertCircle, ArrowRight, Inbox, Loader2, PenLine, RefreshCw } from "lucide-react"
import { toast } from "sonner"

import { api, type PositionRow } from "@/lib/api"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { EmptyState } from "@/components/empty-state"
import { PageHeader } from "@/components/page-header"
import { SortableTable } from "@/components/sortable-table"
import { StatCard } from "@/components/stat-card"
import { cn, fmtMoney, fmtNumber, fmtPct, fmtSignedPct, signClass } from "@/lib/utils"

const STALE_AFTER_DAYS = 3

export function Dashboard() {
	const qc = useQueryClient()
	const { data, isLoading, error } = useQuery({
		queryKey: ["positions"],
		queryFn: api.positions,
	})
	// Views coverage hint; a missing views.yaml (404) simply means zero coverage.
	const views = useQuery({ queryKey: ["views"], queryFn: api.getViews, retry: 0 })

	const refresh = useMutation({
		mutationFn: api.refreshPositions,
		onSuccess: (r) => {
			toast.success(`Snapshot ${r.as_of} saved — ${r.positions} positions`)
			qc.invalidateQueries({ queryKey: ["positions"] })
		},
		onError: (err) => toast.error(`Refresh failed: ${(err as Error).message}`),
	})

	const pullButton = (
		<Button onClick={() => refresh.mutate()} disabled={refresh.isPending}>
			{refresh.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />}
			Pull from IBKR
		</Button>
	)

	if (isLoading) return <DashboardSkeleton />

	// No snapshot yet is the expected first-run state, not an error.
	if (error && (error as Error).message.startsWith("404")) {
		return (
			<div className="space-y-6">
				<PageHeader title="Dashboard" description="Account snapshot and current positions." />
				<EmptyState
					icon={Inbox}
					title="No account snapshot yet"
					body={
						<>
							Configure your IBKR Flex credentials (check{" "}
							<Link to="/settings" className="underline">Settings</Link>), then pull
							your first snapshot. Positions, cash and NAV are stored locally under{" "}
							<code className="rounded bg-muted px-1">data/</code>.
						</>
					}
				>
					{pullButton}
					<Button variant="outline" asChild>
						<Link to="/settings">Check configuration</Link>
					</Button>
				</EmptyState>
			</div>
		)
	}

	if (error) {
		return (
			<div className="space-y-6">
				<PageHeader title="Dashboard" description="Account snapshot and current positions." />
				<Card className="border-destructive/50">
					<CardHeader className="flex flex-row items-center gap-2 space-y-0">
						<AlertCircle className="h-4 w-4 text-destructive" />
						<CardTitle className="text-destructive">Failed to load</CardTitle>
					</CardHeader>
					<CardContent className="text-sm text-destructive">
						{(error as Error).message}
					</CardContent>
				</Card>
			</div>
		)
	}

	if (!data) return null

	const longExp = data.positions.reduce((a, p) => a + Math.max(p.weight, 0), 0)
	const shortExp = data.positions.reduce((a, p) => a + Math.min(p.weight, 0), 0)
	const staleDays = daysSince(data.as_of)

	const heldUnderlyings = new Set(data.positions.map((p) => p.underlying))
	const viewedTickers = new Set((views.data?.underlyings ?? []).map((u) => u.ticker))
	const uncovered = [...heldUnderlyings].filter((t) => !viewedTickers.has(t))

	return (
		<div className="space-y-6">
			<PageHeader
				title="Dashboard"
				description={
					<span className="inline-flex items-center gap-2">
						Snapshot as of {data.as_of}
						{staleDays != null && staleDays > STALE_AFTER_DAYS && (
							<Badge variant="outline" className="border-warning/60 text-warning">
								{staleDays}d old — consider refreshing
							</Badge>
						)}
					</span>
				}
			>
				{pullButton}
			</PageHeader>

			<div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
				<StatCard label="Total NAV" value={fmtMoney(data.total_nav, data.base_currency)} />
				<StatCard
					label="Cash"
					value={fmtMoney(data.cash_base, data.base_currency)}
					hint={`${fmtPct(data.total_nav ? data.cash_base / data.total_nav : 0)} of NAV`}
				/>
				<StatCard
					label="Gross leverage"
					value={fmtPct(data.gross_leverage)}
					hint={`long ${fmtPct(longExp)} · short ${fmtPct(Math.abs(shortExp))}`}
				/>
				<StatCard
					label="Positions"
					value={String(data.positions.length)}
					hint={`${heldUnderlyings.size} underlyings`}
				/>
			</div>

			{views.isSuccess && uncovered.length > 0 && (
				<Card className="border-warning/50 bg-warning-bg/60">
					<CardContent className="flex flex-wrap items-center justify-between gap-3 py-3">
						<div className="flex items-center gap-2 text-sm">
							<PenLine className="h-4 w-4 text-warning" />
							<span>
								<span className="font-medium">{uncovered.length}</span> held underlying
								{uncovered.length > 1 ? "s have" : " has"} no view yet:{" "}
								<span className="text-muted-foreground">
									{uncovered.slice(0, 6).join(", ")}
									{uncovered.length > 6 && ` +${uncovered.length - 6} more`}
								</span>
							</span>
						</div>
						<Button variant="outline" size="sm" asChild>
							<Link to="/views">
								Write views <ArrowRight />
							</Link>
						</Button>
					</CardContent>
				</Card>
			)}

			<Card>
				<CardHeader>
					<CardTitle>Positions</CardTitle>
				</CardHeader>
				<CardContent>
					<PositionsTable rows={data.positions} baseCurrency={data.base_currency} />
				</CardContent>
			</Card>
		</div>
	)
}

// --- positions table ----------------------------------------------------------

function PositionsTable({
	rows,
	baseCurrency,
}: {
	rows: PositionRow[]
	baseCurrency: string
}) {
	const maxAbsWeight = useMemo(
		() => Math.max(...rows.map((r) => Math.abs(r.weight)), 1e-9),
		[rows],
	)

	const columns = useMemo<ColumnDef<PositionRow>[]>(
		() => [
			{
				accessorKey: "underlying",
				header: "Underlying",
				cell: ({ row }) => {
					const p = row.original
					return (
						<span className="font-medium">
							{p.underlying}
							{p.kind === "option" && (
								<span className="ml-2 font-mono text-xs text-muted-foreground">
									{p.option_type} {p.strike} {p.expiration}
								</span>
							)}
						</span>
					)
				},
			},
			{
				accessorKey: "kind",
				header: "Kind",
				cell: ({ getValue }) => (
					<Badge variant={getValue<string>() === "option" ? "secondary" : "outline"}>
						{getValue<string>()}
					</Badge>
				),
			},
			{
				accessorKey: "exchange",
				header: "Exch",
				cell: ({ getValue }) => (
					<span className="text-muted-foreground">{getValue<string>()}</span>
				),
			},
			{
				accessorKey: "side",
				header: "Side",
				cell: ({ getValue }) => {
					const v = getValue<string>()
					return (
						<span className={cn(v.toLowerCase() === "short" && "text-negative")}>
							{v}
						</span>
					)
				},
			},
			{
				accessorKey: "qty",
				header: "Qty",
				meta: { align: "right" },
				cell: ({ getValue }) => (
					<span className="tabular-nums">{fmtNumber(getValue<number>())}</span>
				),
			},
			{
				accessorKey: "current_price",
				header: "Price",
				meta: { align: "right" },
				cell: ({ getValue }) => (
					<span className="tabular-nums">{fmtNumber(getValue<number>())}</span>
				),
			},
			{
				accessorKey: "value_base",
				header: "Value (base)",
				meta: { align: "right" },
				cell: ({ getValue }) => (
					<span className="tabular-nums">
						{fmtMoney(getValue<number>(), baseCurrency)}
					</span>
				),
			},
			{
				id: "weight",
				accessorFn: (r) => r.weight,
				header: "Weight",
				meta: { align: "right" },
				// Biggest positions first regardless of long/short.
				sortingFn: (a, b) => Math.abs(a.original.weight) - Math.abs(b.original.weight),
				cell: ({ getValue }) => {
					const w = getValue<number>()
					return (
						<span className="inline-flex items-center justify-end gap-2">
							<WeightBar weight={w} maxAbs={maxAbsWeight} />
							<span className={cn("tabular-nums", signClass(w))}>{fmtSignedPct(w)}</span>
						</span>
					)
				},
			},
		],
		[baseCurrency, maxAbsWeight],
	)

	const table = useReactTable({
		data: rows,
		columns,
		getCoreRowModel: getCoreRowModel(),
		getSortedRowModel: getSortedRowModel(),
		initialState: { sorting: [{ id: "weight", desc: true }] },
	})

	return <SortableTable table={table} />
}

// Tiny horizontal magnitude bar; direction is carried by the number's color.
function WeightBar({ weight, maxAbs }: { weight: number; maxAbs: number }) {
	const frac = Math.min(Math.abs(weight) / maxAbs, 1)
	return (
		<span className="relative hidden h-1.5 w-16 overflow-hidden rounded-full bg-muted md:inline-block">
			<span
				className={cn(
					"absolute inset-y-0 right-0 rounded-full",
					weight >= 0 ? "bg-positive/70" : "bg-negative/70",
				)}
				style={{ width: `${Math.max(frac * 100, 2)}%` }}
			/>
		</span>
	)
}

function DashboardSkeleton() {
	return (
		<div className="space-y-6">
			<div className="flex items-end justify-between">
				<div className="space-y-2">
					<Skeleton className="h-6 w-40" />
					<Skeleton className="h-4 w-56" />
				</div>
				<Skeleton className="h-9 w-36" />
			</div>
			<div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
				{Array.from({ length: 4 }).map((_, i) => (
					<Skeleton key={i} className="h-[92px] rounded-lg" />
				))}
			</div>
			<Skeleton className="h-72 rounded-lg" />
		</div>
	)
}

function daysSince(iso: string): number | null {
	const d = new Date(`${iso}T00:00:00`)
	if (Number.isNaN(d.getTime())) return null
	return Math.floor((Date.now() - d.getTime()) / 86_400_000)
}
