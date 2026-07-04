import path from "node:path"
import { defineConfig } from "vite"
import react from "@vitejs/plugin-react"

export default defineConfig({
	plugins: [react()],
	resolve: {
		alias: {
			"@": path.resolve(__dirname, "./src"),
		},
	},
	server: {
		port: 5173,
		proxy: {
			// The kellyfolio API server (`kellyfolio serve`). Override the target
			// with VITE_API_TARGET when the API runs on a non-default port.
			"/api": {
				target: process.env.VITE_API_TARGET ?? "http://127.0.0.1:8000",
				changeOrigin: true,
			},
		},
	},
})
