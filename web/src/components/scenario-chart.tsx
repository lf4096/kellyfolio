import { useMemo } from "react"
import { useQuery } from "@tanstack/react-query"
import {
	Area,
	ComposedChart,
	LabelList,
	ReferenceLine,
	ResponsiveContainer,
	Scatter,
	XAxis,
	YAxis,
} from "recharts"

import {
	api,
	type EventShock,
	type Scenario,
	type ShapeFitResponse,
	type ViewDistribution,
} from "@/lib/api"
import { fmtSignedPct } from "@/lib/utils"

const CHART_HEIGHT = 250
const CURVE_SAMPLES = 120
// Tallest element (curve peak or stem) fills this fraction of the plot height,
// leaving headroom for labels.
const STEM_FRACTION = 0.75
const SQRT_2PI = Math.sqrt(2 * Math.PI)

// Right edge of the price axis: quantile that drops the upper TAIL_PCT of
// probability mass. Z_TAIL = Φ⁻¹(1 − TAIL_PCT).
const TAIL_PCT = 0.01
const Z_TAIL = 2.326

const COLOR_PRIMARY = "hsl(var(--primary))"
const COLOR_FOREGROUND = "hsl(var(--foreground))"
const COLOR_MUTED = "hsl(var(--muted-foreground))"
const COLOR_BORDER = "hsl(var(--border))"

function pctLabel(p: number): string {
	return `${(p * 100).toFixed((p * 100) % 1 === 0 ? 0 : 1)}%`
}

function priceLabel(x: number): string {
	const abs = Math.abs(x)
	return x.toFixed(abs >= 1000 ? 0 : abs >= 10 ? 1 : 2)
}

// Fitted-moment math mirrors simulate._moments_from_scenarios: probabilities
// are renormalized, scenarios map to log-returns vs spot.
type FittedPoint = {
	name: string | null
	p: number
	pNorm: number
	price: number
	r: number
}

type Fit = {
	points: FittedPoint[]
	mu: number
	sigma: number
	skew: number
	exkurt: number
}

function fitScenarios(spot: number, scenarios: Scenario[]): Fit | null {
	const valid = scenarios.filter(
		(s) => Number.isFinite(s.p) && s.p > 0 && Number.isFinite(s.price) && s.price > 0,
	)
	if (valid.length === 0) return null
	const pSum = valid.reduce((acc, s) => acc + s.p, 0)
	const points = valid.map((s) => ({
		name: s.name ?? null,
		p: s.p,
		pNorm: s.p / pSum,
		price: s.price,
		r: Math.log(s.price / spot),
	}))
	const mu = points.reduce((acc, s) => acc + s.pNorm * s.r, 0)
	const variance = points.reduce((acc, s) => acc + s.pNorm * (s.r - mu) ** 2, 0)
	const sigma = Math.sqrt(variance)
	if (sigma <= 0) return { points, mu, sigma, skew: 0, exkurt: 0 }
	const skew =
		points.reduce((acc, s) => acc + s.pNorm * (s.r - mu) ** 3, 0) / sigma ** 3
	const exkurt =
		points.reduce((acc, s) => acc + s.pNorm * (s.r - mu) ** 4, 0) / sigma ** 4 - 3
	return { points, mu, sigma, skew, exkurt }
}

// Density-equivalent stem heights so stems and the fitted curve share one
// y-axis: each scenario's mass is spread over the price cell it "owns" —
// the interval between midpoints to its neighbours, edge cells extended
// symmetrically. Height = p / cell width, the same units as the pdf curve,
// so a dot landing on the curve means the fit puts the same mass in that
// neighbourhood. Equal-price scenarios share one cell (masses summed).
// Returns null when fewer than 2 distinct prices exist (no cell widths).
function densityStemHeights(points: FittedPoint[]): Map<number, number> | null {
	const massByPrice = new Map<number, number>()
	for (const s of points) {
		massByPrice.set(s.price, (massByPrice.get(s.price) ?? 0) + s.pNorm)
	}
	const prices = [...massByPrice.keys()].sort((a, b) => a - b)
	if (prices.length < 2) return null
	const n = prices.length
	const bounds: number[] = [Math.max(0, prices[0] - (prices[1] - prices[0]) / 2)]
	for (let i = 0; i + 1 < n; i++) bounds.push((prices[i] + prices[i + 1]) / 2)
	bounds.push(prices[n - 1] + (prices[n - 1] - prices[n - 2]) / 2)
	const heights = new Map<number, number>()
	prices.forEach((p, i) =>
		heights.set(p, (massByPrice.get(p) ?? 0) / (bounds[i + 1] - bounds[i])),
	)
	return heights
}

export type ScenarioMoments = {
	mu: number      // mean log-return over the view horizon
	sigma: number   // stdev of log-return over the view horizon
	skew: number
	exkurt: number
}

// Public view-horizon moments of a scenario set (null when no spot or no valid
// scenario). Annualization is the caller's job — it needs the horizon length.
export function fitScenarioMoments(
	spot: number | null,
	scenarios: Scenario[],
): ScenarioMoments | null {
	if (spot == null || spot <= 0) return null
	const fit = fitScenarios(spot, scenarios)
	if (!fit) return null
	return { mu: fit.mu, sigma: fit.sigma, skew: fit.skew, exkurt: fit.exkurt }
}

// --- warp from server fit (single source of truth: kellyfolio.core.shape) ----

// Standardized monotone transform W of a standard normal and its derivative,
// reconstructed from the backend's fitted parameters. Identity (null) → plain
// lognormal closed form.
type Warp = { w: (z: number) => number; dw: (z: number) => number }

function cfF(z: number, s: number, k: number): number {
	return (
		z +
		((z * z - 1) * s) / 6 +
		((z ** 3 - 3 * z) * k) / 24 -
		((2 * z ** 3 - 5 * z) * s * s) / 36
	)
}

function cfDeriv(z: number, s: number, k: number): number {
	return 1 + (z * s) / 3 + ((z * z - 1) * k) / 8 - ((6 * z * z - 5) * s * s) / 36
}

// Analytic stdev of the CF polynomial of Z~N(0,1) — the n→∞ limit of the
// simulator's empirical re-standardization. In the Hermite basis
// {z, z²−1, z³−3z}: f = (1−s²/36)·He1 + (s/6)·He2 + (k/24−s²/18)·He3.
function cfSd(s: number, k: number): number {
	const c1 = 1 - (s * s) / 36
	const c2 = s / 6
	const c3 = k / 24 - (s * s) / 18
	return Math.sqrt(c1 * c1 + 2 * c2 * c2 + 6 * c3 * c3)
}

function warpFromFit(fit: ShapeFitResponse | undefined): Warp | null {
	if (!fit || fit.kind === "normal") return null
	if (fit.kind === "cf") {
		const s = fit.s ?? 0
		const k = fit.k ?? 0
		const sd = cfSd(s, k)
		return {
			w: (z) => cfF(z, s, k) / sd,
			dw: (z) => cfDeriv(z, s, k) / sd,
		}
	}
	const gamma = fit.gamma ?? 0
	const delta = fit.delta ?? 1
	const mean = fit.mean ?? 0
	const sd = fit.sd ?? 1
	if (fit.kind === "su") {
		return {
			w: (z) => (Math.sinh((z - gamma) / delta) - mean) / sd,
			dw: (z) => Math.cosh((z - gamma) / delta) / (delta * sd),
		}
	}
	// sb: logistic
	const logistic = (z: number) => 1 / (1 + Math.exp(-(z - gamma) / delta))
	return {
		w: (z) => (logistic(z) - mean) / sd,
		dw: (z) => {
			const t = logistic(z)
			return (t * (1 - t)) / (delta * sd)
		},
	}
}

type DotShapeProps = { cx?: number; cy?: number; payload?: { title: string } }

function makeDotShape() {
	return function DotShape(props: unknown) {
		const { cx, cy, payload } = props as DotShapeProps
		if (cx == null || cy == null || !payload) return <g />
		return (
			<circle cx={cx} cy={cy} r={4} fill={COLOR_FOREGROUND}>
				<title>{payload.title}</title>
			</circle>
		)
	}
}

type LabelProps = { x?: number; y?: number; index?: number }

// Two stacked label lines above each dot, staggered by index so neighbours
// don't collide.
function makeStemLabel(lines: { top: string; bottom: string }[]) {
	return function StemLabel(props: unknown) {
		const { x, y, index } = props as LabelProps
		if (x == null || y == null || index == null || !lines[index]) return null
		const yBase = y - (index % 2 === 0 ? 12 : 38)
		return (
			<g>
				<text
					x={x}
					y={yBase - 12}
					textAnchor="middle"
					fontSize={10}
					fill={COLOR_FOREGROUND}
				>
					{lines[index].top}
				</text>
				<text x={x} y={yBase} textAnchor="middle" fontSize={10} fill={COLOR_MUTED}>
					{lines[index].bottom}
				</text>
			</g>
		)
	}
}

export function ScenarioDensityChart({
	spot,
	scenarios,
	distribution = "normal",
}: {
	spot: number | null
	scenarios: Scenario[]
	distribution?: ViewDistribution
}) {
	const fit = useMemo(
		() => (spot != null && spot > 0 ? fitScenarios(spot, scenarios) : null),
		[spot, scenarios],
	)

	const hasCurve = fit != null && fit.sigma > 1e-9
	const wantShape =
		hasCurve &&
		distribution !== "normal" &&
		(Math.abs(fit.skew) > 1e-6 || Math.abs(fit.exkurt) > 1e-6)
	// Moments rounded for a stable cache key while typing.
	const skewR = wantShape ? Math.round(fit.skew * 1e4) / 1e4 : 0
	const exkurtR = wantShape ? Math.round(fit.exkurt * 1e4) / 1e4 : 0
	const shapeQ = useQuery({
		queryKey: ["shapeFit", distribution, skewR, exkurtR],
		queryFn: () => api.shapeFit(skewR, exkurtR, distribution),
		enabled: wantShape,
		staleTime: Infinity,
	})

	if (spot == null || spot <= 0) {
		return <ChartHint text="Set a current price to plot the fitted distribution." />
	}
	if (!fit) {
		return (
			<ChartHint text="Add scenarios with positive probability and price to plot the fitted distribution." />
		)
	}

	const { points, mu, sigma, skew, exkurt } = fit
	const shapeFit = wantShape ? shapeQ.data : undefined
	const warp = warpFromFit(shapeFit)

	// Price axis is zero-based; the far end cuts the upper TAIL_PCT of the
	// sampled mass (its quantile) while still covering every scenario and spot.
	const qTail = warp
		? spot * Math.exp(mu + sigma * warp.w(Z_TAIL))
		: spot * Math.exp(mu + Z_TAIL * sigma)
	const hi =
		Math.max(...points.map((s) => s.price), spot, hasCurve ? qTail : 0) * 1.04

	// Density the simulator draws from: plain lognormal, or the warped normal
	// (Cornish-Fisher / Johnson) reconstructed from the backend fit. Warped
	// densities are traced parametrically over z (x = spot·e^{μ+σ·W(z)} is
	// monotone in z, pdf(x) = φ(z)/(x·σ·W'(z))). Properly normalized so the
	// curve shares y-units with the density-equivalent stems. A degenerate view
	// keeps the chart data shape but flattens the curve to zero (Area not
	// rendered).
	let curve: { price: number; density: number }[]
	if (!hasCurve) {
		curve = points.map((s) => ({ price: s.price, density: 0 }))
	} else if (warp) {
		curve = [{ price: 0, density: 0 }]
		for (let i = 0; i <= 2 * CURVE_SAMPLES; i++) {
			const z = -4 + (8 * i) / (2 * CURVE_SAMPLES)
			const x = spot * Math.exp(mu + sigma * warp.w(z))
			if (x > hi) break
			const slope = warp.dw(z)
			if (slope <= 0) continue
			curve.push({
				price: x,
				density: Math.exp((-z * z) / 2) / (SQRT_2PI * x * sigma * slope),
			})
		}
	} else {
		curve = Array.from({ length: CURVE_SAMPLES + 1 }, (_, i) => {
			const x = (hi * i) / CURVE_SAMPLES
			const density =
				x > 0
					? Math.exp(-((Math.log(x / spot) - mu) ** 2) / (2 * sigma * sigma)) /
						(SQRT_2PI * sigma * x)
					: 0
			return { price: x, density }
		})
	}

	// Stems share the curve's y-axis in density units (p / price-cell width)
	// whenever cells are defined; a single-price view falls back to raw
	// probability (the axis is arbitrary there — no curve to compare against).
	const stemHeights = hasCurve ? densityStemHeights(points) : null
	const stemOf = (s: FittedPoint) => stemHeights?.get(s.price) ?? s.pNorm

	const dots = points.map((s) => ({
		...s,
		stem: stemOf(s),
		title: `${s.name ? `${s.name} ` : ""}${pctLabel(s.p)} @ ${priceLabel(s.price)} (log-return ${(s.r * 100).toFixed(1)}%)`,
	}))
	const labels = points.map((s) => ({
		top: `${s.name ? `${s.name} ` : ""}${pctLabel(s.p)}`,
		bottom: priceLabel(s.price),
	}))
	// One shared scale: the tallest element — curve peak or stem — sits at
	// STEM_FRACTION of the panel, so curve and stem heights are comparable.
	const curveMax = Math.max(...curve.map((c) => c.density), 0)
	const stemMax = Math.max(...points.map(stemOf))
	const yMax =
		(stemHeights != null ? Math.max(curveMax, stemMax) : stemMax) / STEM_FRACTION

	return (
		<figure className="space-y-1">
			<div className="rounded-md border bg-muted/20">
				<ResponsiveContainer width="100%" height={CHART_HEIGHT}>
					<ComposedChart
						data={curve}
						margin={{ top: 48, right: 16, bottom: 4, left: 16 }}
					>
						<XAxis
							dataKey="price"
							type="number"
							domain={[0, hi]}
							tickFormatter={priceLabel}
							tick={{ fontSize: 10, fill: COLOR_MUTED }}
							tickLine={false}
							axisLine={{ stroke: COLOR_BORDER }}
						/>
						{/* Two axis ids (Area vs Scatter data sources) pinned to ONE
						    shared domain — curve and stems are directly comparable. */}
						<YAxis yAxisId="density" hide domain={[0, yMax]} />
						<YAxis yAxisId="stems" hide domain={[0, yMax]} dataKey="stem" />
						{hasCurve && (
							<Area
								yAxisId="density"
								dataKey="density"
								type="monotone"
								stroke={COLOR_PRIMARY}
								strokeWidth={1.5}
								fill={COLOR_PRIMARY}
								fillOpacity={0.1}
								isAnimationActive={false}
								activeDot={false}
							/>
						)}
						<ReferenceLine
							yAxisId="density"
							x={spot}
							stroke={COLOR_MUTED}
							strokeOpacity={0.6}
							strokeDasharray="3 3"
							label={{
								value: `spot ${priceLabel(spot)}`,
								position: "top",
								fontSize: 10,
								fill: COLOR_MUTED,
							}}
						/>
						{points.map((s, i) => (
							<ReferenceLine
								key={i}
								yAxisId="stems"
								segment={[
									{ x: s.price, y: 0 },
									{ x: s.price, y: stemOf(s) },
								]}
								stroke={COLOR_FOREGROUND}
								strokeOpacity={0.5}
							/>
						))}
						<Scatter
							yAxisId="stems"
							data={dots}
							isAnimationActive={false}
							shape={makeDotShape()}
						>
							<LabelList content={makeStemLabel(labels)} />
						</Scatter>
					</ComposedChart>
				</ResponsiveContainer>
			</div>
			<figcaption className="text-xs text-muted-foreground">
				Fitted log-return at view horizon: μ = {(mu * 100).toFixed(1)}% · σ ={" "}
				{(sigma * 100).toFixed(1)}%
				{hasCurve && ` · skew = ${skew.toFixed(2)} · ex.kurt = ${exkurt.toFixed(2)}`}
				{hasCurve
					? ` — ${describeCurve(distribution, shapeFit)}; stems share the curve's density scale (probability ÷ price-cell width), so a dot on the curve means the fit matches that neighbourhood; axis truncated at the ${((1 - TAIL_PCT) * 100).toFixed(0)}th percentile.`
					: " — zero variance, no curve to draw."}
			</figcaption>
		</figure>
	)
}

// Event shocks are sampled discretely (no fitted curve) — show probability
// stems over shock %.
export function ShockStemChart({ shocks }: { shocks: EventShock[] }) {
	const valid = shocks.filter(
		(s) => Number.isFinite(s.p) && s.p > 0 && Number.isFinite(s.shock_pct),
	)
	if (valid.length === 0) {
		return <ChartHint text="Add shocks with positive probability to plot the distribution." />
	}

	const shockLabel = (v: number) => `${v > 0 ? "+" : ""}${v}%`
	const xs = [...valid.map((s) => s.shock_pct), 0]
	const span = Math.max(...xs) - Math.min(...xs) || 10
	const lo = Math.min(...xs) - span * 0.1
	const hi = Math.max(...xs) + span * 0.1

	const dots = valid.map((s) => ({
		...s,
		title: `${s.name ? `${s.name} ` : ""}${pctLabel(s.p)} @ ${shockLabel(s.shock_pct)}`,
	}))
	const labels = valid.map((s) => ({
		top: `${s.name ? `${s.name} ` : ""}${pctLabel(s.p)}`,
		bottom: shockLabel(s.shock_pct),
	}))
	const probMax = Math.max(...valid.map((s) => s.p)) / STEM_FRACTION

	return (
		<figure className="space-y-1">
			<div className="rounded-md border bg-muted/20">
				<ResponsiveContainer width="100%" height={CHART_HEIGHT}>
					<ComposedChart
						data={valid}
						margin={{ top: 48, right: 16, bottom: 4, left: 16 }}
					>
						<XAxis
							dataKey="shock_pct"
							type="number"
							domain={[lo, hi]}
							tickFormatter={shockLabel}
							tick={{ fontSize: 10, fill: COLOR_MUTED }}
							tickLine={false}
							axisLine={{ stroke: COLOR_BORDER }}
						/>
						<YAxis hide domain={[0, probMax]} dataKey="p" />
						<ReferenceLine
							x={0}
							stroke={COLOR_MUTED}
							strokeOpacity={0.6}
							strokeDasharray="3 3"
							label={{ value: "0%", position: "top", fontSize: 10, fill: COLOR_MUTED }}
						/>
						{valid.map((s, i) => (
							<ReferenceLine
								key={i}
								segment={[
									{ x: s.shock_pct, y: 0 },
									{ x: s.shock_pct, y: s.p },
								]}
								stroke={COLOR_FOREGROUND}
								strokeOpacity={0.5}
							/>
						))}
						<Scatter data={dots} isAnimationActive={false} shape={makeDotShape()}>
							<LabelList content={makeStemLabel(labels)} />
						</Scatter>
					</ComposedChart>
				</ResponsiveContainer>
			</div>
			<figcaption className="text-xs text-muted-foreground">
				Discrete event distribution — shocks are sampled as-is (no curve is fitted);
				stem height ∝ probability.
			</figcaption>
		</figure>
	)
}

// Event views resolve as a discrete distribution of terminal prices on the
// event date — the simulator samples the scenarios as-is (no fitted curve).
// Probability stems over price, with a spot marker, mirror what's sampled.
export function ScenarioStemChart({
	spot,
	scenarios,
}: {
	spot: number | null
	scenarios: Scenario[]
}) {
	const valid = scenarios.filter(
		(s) => Number.isFinite(s.p) && s.p > 0 && Number.isFinite(s.price) && s.price > 0,
	)
	if (valid.length === 0) {
		return (
			<ChartHint text="Add scenarios with positive probability and price to plot the distribution." />
		)
	}

	const pSum = valid.reduce((acc, s) => acc + s.p, 0)
	const points = valid.map((s) => ({ ...s, pNorm: s.p / pSum }))
	const hasSpot = spot != null && spot > 0
	const hi = Math.max(...points.map((s) => s.price), hasSpot ? spot : 0) * 1.08

	const dots = points.map((s) => ({
		...s,
		title: `${s.name ? `${s.name} ` : ""}${pctLabel(s.pNorm)} @ ${priceLabel(s.price)}`,
	}))
	const labels = points.map((s) => ({
		top: `${s.name ? `${s.name} ` : ""}${pctLabel(s.pNorm)}`,
		bottom: priceLabel(s.price),
	}))
	const probMax = Math.max(...points.map((s) => s.pNorm)) / STEM_FRACTION
	const expPrice = points.reduce((acc, s) => acc + s.pNorm * s.price, 0)

	return (
		<figure className="space-y-1">
			<div className="rounded-md border bg-muted/20">
				<ResponsiveContainer width="100%" height={CHART_HEIGHT}>
					<ComposedChart data={points} margin={{ top: 48, right: 16, bottom: 4, left: 16 }}>
						<XAxis
							dataKey="price"
							type="number"
							domain={[0, hi]}
							tickFormatter={priceLabel}
							tick={{ fontSize: 10, fill: COLOR_MUTED }}
							tickLine={false}
							axisLine={{ stroke: COLOR_BORDER }}
						/>
						<YAxis hide domain={[0, probMax]} dataKey="pNorm" />
						{hasSpot && (
							<ReferenceLine
								x={spot}
								stroke={COLOR_MUTED}
								strokeOpacity={0.6}
								strokeDasharray="3 3"
								label={{
									value: `spot ${priceLabel(spot)}`,
									position: "top",
									fontSize: 10,
									fill: COLOR_MUTED,
								}}
							/>
						)}
						{points.map((s, i) => (
							<ReferenceLine
								key={i}
								segment={[
									{ x: s.price, y: 0 },
									{ x: s.price, y: s.pNorm },
								]}
								stroke={COLOR_FOREGROUND}
								strokeOpacity={0.5}
							/>
						))}
						<Scatter data={dots} isAnimationActive={false} shape={makeDotShape()}>
							<LabelList content={makeStemLabel(labels)} />
						</Scatter>
					</ComposedChart>
				</ResponsiveContainer>
			</div>
			<figcaption className="text-xs text-muted-foreground">
				Discrete event distribution — the simulator samples these prices as-is on
				the event date (stem height ∝ probability). Expected price{" "}
				{priceLabel(expPrice)}
				{hasSpot && ` (${fmtSignedPct(expPrice / spot - 1)} vs spot)`}.
			</figcaption>
		</figure>
	)
}

function describeCurve(
	distribution: ViewDistribution,
	fit: ShapeFitResponse | undefined,
): string {
	if (distribution === "normal" || !fit || fit.kind === "normal") {
		return "lognormal price density the simulator draws from"
	}
	const applied = `applied skew ${fit.skew_applied.toFixed(2)} / ex.kurt ${fit.exkurt_applied.toFixed(2)}`
	if (fit.kind === "cf") return `Cornish-Fisher-warped density (${applied})`
	return `Johnson ${fit.kind.toUpperCase()}-warped density (${applied})`
}

function ChartHint({ text }: { text: string }) {
	return (
		<div className="rounded-md border border-dashed px-3 py-6 text-center text-xs text-muted-foreground">
			{text}
		</div>
	)
}
