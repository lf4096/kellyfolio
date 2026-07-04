import type { LucideIcon } from "lucide-react"
import type { ReactNode } from "react"

// Friendly empty/onboarding state: icon in a soft ring, short title, body
// copy, and optional actions. Used instead of raw error cards whenever the
// absence of data is an expected part of the workflow.
export function EmptyState({
	icon: Icon,
	title,
	body,
	children,
}: {
	icon: LucideIcon
	title: string
	body?: ReactNode
	children?: ReactNode
}) {
	return (
		<div className="flex flex-col items-center justify-center rounded-lg border border-dashed px-6 py-14 text-center">
			<div className="flex h-11 w-11 items-center justify-center rounded-full bg-accent">
				<Icon className="h-5 w-5 text-accent-foreground" />
			</div>
			<h3 className="mt-4 text-base font-semibold">{title}</h3>
			{body && <div className="mt-1.5 max-w-md text-sm text-muted-foreground">{body}</div>}
			{children && <div className="mt-5 flex flex-wrap items-center justify-center gap-2">{children}</div>}
		</div>
	)
}
