import { Card, CardContent } from "@/components/ui/card"
import { cn } from "@/lib/utils"

export type StatTone = "default" | "positive" | "negative" | "warning"

const TONE_CLS: Record<StatTone, string> = {
	default: "",
	positive: "text-positive",
	negative: "text-negative",
	warning: "text-warning",
}

// One stat, one card. `tone` colors the value with the market semantics
// palette; `hint` is a small caption under the value.
export function StatCard({
	label,
	value,
	hint,
	tone = "default",
	className,
}: {
	label: string
	value: string
	hint?: string
	tone?: StatTone
	className?: string
}) {
	return (
		<Card className={cn(tone === "warning" && "border-warning/50", className)}>
			<CardContent className="p-4">
				<div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
					{label}
				</div>
				<div className={cn("mt-1.5 text-2xl font-semibold tabular-nums tracking-tight", TONE_CLS[tone])}>
					{value}
				</div>
				{hint && <div className="mt-0.5 text-[11px] text-muted-foreground">{hint}</div>}
			</CardContent>
		</Card>
	)
}
