import { Route, Routes } from "react-router-dom"
import { TrendingUp } from "lucide-react"

import { HealthDot } from "@/components/health-dot"
import { Nav } from "@/components/nav"
import { ThemeToggle } from "@/components/theme-toggle"
import { Toaster } from "@/components/ui/sonner"
import { Dashboard } from "@/pages/Dashboard"
import { Explain } from "@/pages/Explain"
import { Settings } from "@/pages/Settings"
import { Views } from "@/pages/Views"
import { RunDetail, Runs } from "@/pages/Runs"

export function App() {
	return (
		<div className="min-h-screen bg-background">
			<header className="sticky top-0 z-40 border-b bg-background/80 backdrop-blur supports-[backdrop-filter]:bg-background/60">
				<div className="container flex h-14 items-center gap-4">
					<div className="flex items-center gap-2.5">
						<span className="flex h-7 w-7 items-center justify-center rounded-md bg-primary text-primary-foreground">
							<TrendingUp className="h-4 w-4" />
						</span>
						<div className="leading-none">
							<h1 className="text-[15px] font-semibold tracking-tight">kellyfolio</h1>
							<p className="mt-0.5 hidden text-[11px] text-muted-foreground md:block">
								views in · Kelly weights out
							</p>
						</div>
					</div>
					<div className="ml-4">
						<Nav />
					</div>
					<div className="ml-auto flex items-center gap-3">
						<HealthDot />
						<ThemeToggle />
					</div>
				</div>
			</header>
			<main className="container py-6">
				<Routes>
					<Route path="/" element={<Dashboard />} />
					<Route path="/views" element={<Views />} />
					<Route path="/explain" element={<Explain />} />
					<Route path="/runs" element={<Runs />} />
					<Route path="/runs/:runId" element={<RunDetail />} />
					<Route path="/settings" element={<Settings />} />
				</Routes>
			</main>
			<Toaster />
		</div>
	)
}
