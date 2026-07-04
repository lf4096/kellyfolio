"""Render an ``Allocation`` result as a plain-text report."""

from __future__ import annotations

import math

from kellyfolio.engine import Allocation, PositionRow


def render(alloc: Allocation) -> str:
	cfg = alloc.cfg
	lines: list[str] = []
	lines.append(
		f"=== Portfolio Allocation Report "
		f"(as of {alloc.as_of}, horizon: {cfg.rebalance_horizon_days}d, "
		f"kelly: {cfg.kelly_fraction:g}, paths: {alloc.n_paths:,}) ==="
	)
	lines.append("")
	lines.append(_format_header())
	lines.append(_sep())

	for row in _sort_rows(alloc.rows):
		lines.append(_format_row(row))
	lines.append(_sep())
	lines.append("")
	lines.extend(_summary(alloc))
	if alloc.notes:
		lines.append("")
		lines.append("Notes:")
		for n in alloc.notes:
			lines.append(f"  - {n}")
	return "\n".join(lines)


def _sort_rows(rows: list[PositionRow]) -> list[PositionRow]:
	def key(r: PositionRow) -> tuple:
		kind_order = {"stock": 0, "option": 1, "cash": 2}.get(r.kind, 3)
		return (kind_order, -abs(r.current_weight))
	return sorted(rows, key=key)


def _format_header() -> str:
	return (
		f"{'Position':<24}{'Mode':>9}{'Cur %':>8}{'Tgt %':>8}{'Tgt $':>11}{'Tgt Qty':>11}{'Trade':>14}  "
		f"{'E[Ret]':>8}{'Impl':>8}{'Vol':>8}{'Sharpe':>8}{'VwVol':>7}{'IV':>7}{'Delta':>7}"
	)


def _sep() -> str:
	return "-" * 134


def _format_row(r: PositionRow) -> str:
	cw = _pct(r.current_weight)
	tw = _pct(r.target_weight)
	tgt_d = _money(r.target_value_base)
	tgt_q = f"{r.target_qty:>11,.0f}" if not math.isnan(r.target_qty) else f"{'-':>11}"
	trade = _delta(r.target_value_base - r.value_base)
	mu_s = _pct(r.mu) if not math.isnan(r.mu) else "    -  "
	impl_s = _pct(r.implied_return) if not math.isnan(r.implied_return) else "    -  "
	sig_s = _pct(r.sigma) if not math.isnan(r.sigma) else "    -  "
	if not math.isnan(r.mu) and r.sigma > 0:
		sharpe = f"{r.mu / r.sigma:>8.2f}"
	else:
		sharpe = f"{'-':>8}"
	vwvol = f"{r.view_vol*100:>6.1f}%" if not math.isnan(r.view_vol) else f"{'-':>7}"
	iv = f"{r.implied_vol*100:>6.1f}%" if not math.isnan(r.implied_vol) else f"{'-':>7}"
	delta = f"{r.delta:>7.2f}" if not math.isnan(r.delta) else f"{'-':>7}"
	return (
		f"{r.id:<24}{r.mode:>9}{cw:>8}{tw:>8}{tgt_d:>11}{tgt_q}{trade:>14}  "
		f"{mu_s:>8}{impl_s:>8}{sig_s:>8}{sharpe}{vwvol}{iv}{delta}"
	)


def _summary(alloc: Allocation) -> list[str]:
	cfg = alloc.cfg
	days = cfg.rebalance_horizon_days
	growth = alloc.expected_growth
	annualized = (1 + growth) ** (365.0 / days) - 1 if growth > -1 else float("nan")
	return [
		"Portfolio:",
		f"  Total NAV (base ccy):           ${alloc.total_nav:,.0f}",
		f"  Gross leverage (target):        {alloc.gross_leverage_target:.2f}x  "
		f"(cap {cfg.max_leverage:.2f}x, kelly {cfg.kelly_fraction:g})",
		f"  Expected log growth ({days}d):    {growth*100:+.2f}%  "
		f"(annualized {annualized*100:+.2f}%)",
		f"  Portfolio mean ({days}d):         {alloc.port_mean*100:+.2f}%",
		f"  Portfolio stdev ({days}d):        +/-{alloc.port_std*100:.2f}%",
		f"  5% VaR ({days}d):                 {alloc.port_var_5*100:+.2f}%",
		f"  Worst path ({days}d):             {alloc.port_worst*100:+.2f}%",
		f"  Correlation condition:          {alloc.corr_condition:,.0f}"
		+ ("  (>100: collinear, weights unstable)" if alloc.corr_condition > 100 else ""),
		"",
		"  Impl = expected return your CURRENT weight implies; compare to E[Ret]:",
		"        Impl > E[Ret] -> overweight vs view; Impl < E[Ret] -> room to add.",
		f"  Vol = position vol over the {days}d horizon.  VwVol / IV = annualized underlying vol",
		"        (your view vs the option market) -> IV > VwVol means the option is expensive vol.",
	]


def _pct(x: float) -> str:
	return f"{x*100:+6.2f}%" if abs(x) >= 0.0005 else "  0.00%"


def _delta(x: float) -> str:
	if abs(x) < 1:
		return "    -"
	sign = "+" if x > 0 else "-"
	return f"{sign}${abs(x):,.0f}"


def _money(x: float) -> str:
	"""Compact absolute dollar amount: $3.58M / $715K / $420."""
	ax = abs(x)
	if ax >= 1e6:
		return f"${x / 1e6:,.2f}M"
	if ax >= 1e3:
		return f"${x / 1e3:,.0f}K"
	return f"${x:,.0f}"
