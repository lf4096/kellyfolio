import { useEffect, useState } from "react"
import { Moon, Sun } from "lucide-react"

import { Button } from "@/components/ui/button"

const STORAGE_KEY = "kellyfolio-theme"

function currentlyDark(): boolean {
	return document.documentElement.classList.contains("dark")
}

// The initial class is applied by an inline script in index.html (before first
// paint); this component only reflects and flips it.
export function ThemeToggle() {
	const [dark, setDark] = useState(currentlyDark)

	useEffect(() => {
		document.documentElement.classList.toggle("dark", dark)
		try {
			localStorage.setItem(STORAGE_KEY, dark ? "dark" : "light")
		} catch {
			// Private mode etc. — theme just won't persist.
		}
	}, [dark])

	return (
		<Button
			variant="ghost"
			size="icon"
			aria-label={dark ? "Switch to light theme" : "Switch to dark theme"}
			onClick={() => setDark((d) => !d)}
		>
			{dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
		</Button>
	)
}
