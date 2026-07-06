import type { ReactNode } from "react"

// Uniform page top: title + one-line description on the left, actions on the
// right. Every page starts with one of these so the app reads as one surface.
export function PageHeader({
	title,
	description,
	children,
}: {
	title: string
	description?: ReactNode
	children?: ReactNode
}) {
	return (
		<div className="flex flex-wrap items-end justify-between gap-3">
			<div>
				<h2 className="text-xl font-semibold tracking-tight">{title}</h2>
				{description && (
					<div className="mt-0.5 text-sm text-muted-foreground">{description}</div>
				)}
			</div>
			{children && <div className="flex items-center gap-2">{children}</div>}
		</div>
	)
}
