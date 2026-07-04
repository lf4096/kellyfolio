import { clsx, type ClassValue } from "clsx"
import { twMerge } from "tailwind-merge"

export function cn(...inputs: ClassValue[]) {
	return twMerge(clsx(inputs))
}

const NF_NUMBER = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 })
const NF_PCT = new Intl.NumberFormat("en-US", {
	style: "percent",
	minimumFractionDigits: 2,
	maximumFractionDigits: 2,
})

const ISO_CCY = /^[A-Z]{3}$/
const MONEY_CACHE = new Map<string, Intl.NumberFormat>()

function moneyFmt(ccy: string): Intl.NumberFormat {
	const key = ISO_CCY.test(ccy) ? ccy : "USD"
	let fmt = MONEY_CACHE.get(key)
	if (!fmt) {
		fmt = new Intl.NumberFormat("en-US", {
			style: "currency",
			currency: key,
			maximumFractionDigits: 0,
		})
		MONEY_CACHE.set(key, fmt)
	}
	return fmt
}

export function fmtNumber(n: number) {
	return NF_NUMBER.format(n)
}

export function fmtPct(n: number) {
	return NF_PCT.format(n)
}

export function fmtMoney(n: number, ccy = "USD") {
	// Non-ISO labels (e.g. Flex's "BASE_SUMMARY" placeholder) fall back to USD
	// so users see a real $ amount instead of "BASE_SUMMARY 14,832".
	return moneyFmt(ccy).format(n)
}

const NF_PCT_SIGNED = new Intl.NumberFormat("en-US", {
	style: "percent",
	minimumFractionDigits: 2,
	maximumFractionDigits: 2,
	signDisplay: "exceptZero",
})

export function fmtSignedPct(n: number) {
	return NF_PCT_SIGNED.format(n)
}

// Market-semantics color class for a signed number; `eps` keeps hairline
// values neutral instead of flickering green/red.
export function signClass(n: number, eps = 1e-9): string {
	if (n > eps) return "text-positive"
	if (n < -eps) return "text-negative"
	return "text-muted-foreground"
}

// Nullable-aware variants: the backend serializes NaN/inf portfolio stats to
// null (JSON has no NaN), so degenerate runs must render "—", not a coerced
// "0.00%" that masquerades as a real zero.
export function fmtPctN(n: number | null | undefined) {
	return n == null ? "—" : NF_PCT.format(n)
}

export function fmtSignedPctN(n: number | null | undefined) {
	return n == null ? "—" : NF_PCT_SIGNED.format(n)
}
