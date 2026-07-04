import { useQuery } from "@tanstack/react-query"

import { api } from "@/lib/api"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { PageHeader } from "@/components/page-header"

// Read-only runtime configuration. Values come from environment variables
// (see .env.example); secrets are shown only as configured / not configured.
// Domain configuration (scenarios, Kelly fraction, caps) lives on the Views
// page — this page covers everything the app reads at startup.
export function Settings() {
	const { data, isLoading, error } = useQuery({
		queryKey: ["settings"],
		queryFn: api.getSettings,
	})

	if (isLoading) return <p className="text-sm text-muted-foreground">Loading…</p>
	if (error || !data) {
		return (
			<p className="text-sm text-destructive">
				Could not load settings: {error instanceof Error ? error.message : "unknown error"}
			</p>
		)
	}

	const rows: { label: string; env: string; value: React.ReactNode }[] = [
		{
			label: "Data directory",
			env: "DATA_DIR",
			value: <code className="text-xs">{data.data_dir}</code>,
		},
		{
			label: "Flex Web Service credentials",
			env: "FLEX_TOKEN / FLEX_QUERY_ID",
			value: data.flex_configured ? (
				<Badge variant="secondary">configured</Badge>
			) : (
				<Badge variant="destructive">not configured</Badge>
			),
		},
		{
			label: "Flex endpoint",
			env: "FLEX_BASE_URL",
			value: <code className="text-xs break-all">{data.flex_base_url}</code>,
		},
		{
			label: "TWS / Gateway host",
			env: "IBKR_HOST",
			value: <code className="text-xs">{data.ibkr_host}</code>,
		},
		{
			label: "TWS / Gateway ports (tried in order)",
			env: "IBKR_PORTS",
			value: <code className="text-xs">{data.ibkr_ports.join(", ")}</code>,
		},
		{
			label: "TWS API client id",
			env: "IBKR_CLIENT_ID",
			value: <code className="text-xs">{data.ibkr_client_id}</code>,
		},
		{
			label: "Allowed CORS origins",
			env: "CORS_ORIGINS",
			value: <code className="text-xs break-all">{data.cors_origins.join(", ")}</code>,
		},
	]

	return (
		<div className="max-w-2xl space-y-6">
			<PageHeader
				title="Settings"
				description="Effective runtime configuration — read-only; edit via .env and restart."
			/>
			<Card>
				<CardHeader>
					<CardTitle>Runtime configuration</CardTitle>
				</CardHeader>
				<CardContent>
					<dl className="divide-y">
						{rows.map((r) => (
							<div key={r.env} className="flex items-center justify-between gap-4 py-2.5">
								<dt>
									<div className="text-sm">{r.label}</div>
									<div className="text-xs text-muted-foreground">
										{data.env_prefix}
										{r.env}
									</div>
								</dt>
								<dd className="text-right">{r.value}</dd>
							</div>
						))}
					</dl>
					<p className="mt-4 text-xs text-muted-foreground">
						These values are read from environment variables (or a local{" "}
						<code>.env</code> file — see <code>.env.example</code>) when the server
						starts, and are read-only here: secrets never round-trip through the
						browser. Scenario and optimizer configuration is edited on the{" "}
						<a className="underline" href="/views">
							Views
						</a>{" "}
						page.
					</p>
				</CardContent>
			</Card>
		</div>
	)
}
