import { NavLink } from "react-router-dom"
import { cn } from "@/lib/utils"

const items = [
	{ to: "/", label: "Dashboard", end: true },
	{ to: "/views", label: "Views" },
	{ to: "/explain", label: "Explain" },
	{ to: "/runs", label: "Runs" },
	{ to: "/settings", label: "Settings" },
]

export function Nav() {
	return (
		<nav className="flex items-center gap-1">
			{items.map((it) => (
				<NavLink
					key={it.to}
					to={it.to}
					end={it.end}
					className={({ isActive }) =>
						cn(
							"rounded-md px-3 py-1.5 text-sm font-medium transition-colors",
							isActive
								? "bg-secondary text-secondary-foreground"
								: "text-muted-foreground hover:bg-secondary/50 hover:text-foreground",
						)
					}
				>
					{it.label}
				</NavLink>
			))}
		</nav>
	)
}
