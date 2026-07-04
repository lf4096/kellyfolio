import { useQuery } from "@tanstack/react-query"

import { cn } from "@/lib/utils"

async function ping(): Promise<boolean> {
	const res = await fetch("/api/health", { headers: { Accept: "application/json" } })
	return res.ok
}

// Small connection indicator for the header: green = API reachable.
export function HealthDot() {
	const { data, isError } = useQuery({
		queryKey: ["health"],
		queryFn: ping,
		refetchInterval: 30_000,
		retry: 0,
	})
	const ok = data === true && !isError
	return (
		<span
			className="hidden items-center gap-1.5 text-xs text-muted-foreground sm:flex"
			title={ok ? "API server reachable" : "API server unreachable — run `kellyfolio serve`"}
		>
			<span
				className={cn(
					"h-2 w-2 rounded-full",
					ok ? "bg-positive" : "bg-negative animate-pulse",
				)}
			/>
			{ok ? "API" : "API offline"}
		</span>
	)
}
