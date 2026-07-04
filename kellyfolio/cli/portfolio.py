"""`portfolio` command: Kelly-based position sizing from subjective views.

Subcommands:
* ``kellyfolio portfolio init``    — scan the latest account snapshot, emit views.yaml.template
* ``kellyfolio portfolio run``     — run the allocation and print a report
* ``kellyfolio portfolio``         — alias for ``run`` when no subcommand is given
* ``kellyfolio portfolio explain`` — per-ticker derivation of (μ, σ) from a view
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from kellyfolio import config, engine, report
from kellyfolio.data import accounts, providers
from kellyfolio.data import views as views_store

NAME = "portfolio"
HELP = "Kelly-based position sizing from subjective views"

log = logging.getLogger(__name__)


def add_parser(subparsers: argparse._SubParsersAction) -> None:
	parser = subparsers.add_parser(NAME, help=HELP, description=HELP)
	parser.set_defaults(func=_run)
	_add_run_args(parser)

	subs = parser.add_subparsers(dest="subcommand")

	p_init = subs.add_parser("init", help="Generate views.yaml.template from latest account snapshot")
	p_init.add_argument("--account", type=Path, help="Path to an account snapshot (default: latest)")
	p_init.add_argument(
		"--out", type=Path, default=None,
		help="Output path (default: <data dir>/views.yaml.template)",
	)
	p_init.add_argument(
		"--no-spot-fetch", action="store_true",
		help="Skip the market-data spot lookup for option-only underlyings",
	)
	p_init.add_argument("--provider", choices=["auto", "ibkr", "yfinance"], default="auto")
	p_init.add_argument("--ibkr-host", default=config.IBKR_HOST)
	p_init.add_argument("--ibkr-port", type=int)
	p_init.add_argument("--ibkr-client-id", type=int, default=config.IBKR_CLIENT_ID)
	p_init.add_argument("--verbose", "-v", action="store_true")
	p_init.set_defaults(func=_run_init)

	p_run = subs.add_parser("run", help="Run optimization and print report")
	_add_run_args(p_run)
	p_run.set_defaults(func=_run)

	p_exp = subs.add_parser("explain", help="Show how a single underlying's view becomes its (mu_T, sigma_T)")
	p_exp.add_argument("ticker", help="Underlying ticker, e.g. ACME")
	p_exp.add_argument("--views", type=Path, default=None)
	p_exp.add_argument("--account", type=Path, help="Path to an account snapshot (default: latest)")
	p_exp.set_defaults(func=_run_explain)


def _unit_fraction(s: str) -> float:
	"""argparse type for a fraction in (0, 1] — rejects bad --kelly-fraction
	values up front instead of letting a pydantic ValidationError surface deep
	inside the run, after the provider has already connected."""
	try:
		v = float(s)
	except ValueError:
		raise argparse.ArgumentTypeError(f"{s!r} is not a number")
	if not (0.0 < v <= 1.0):
		raise argparse.ArgumentTypeError(f"must be in (0, 1], got {v}")
	return v


def _add_run_args(p: argparse.ArgumentParser) -> None:
	p.add_argument("--account", type=Path, help="Path to an account snapshot (default: latest)")
	p.add_argument("--views", type=Path, default=None,
		help="Path to views.yaml (default: <data dir>/views.yaml)")
	p.add_argument("--output", type=Path, help="Also write the report to this file")
	p.add_argument("--missing-view", choices=["error", "hold", "passive", "skip"],
		help="Override views.yaml `missing_view`")
	p.add_argument("--kelly-fraction", type=_unit_fraction,
		help="Override views.yaml `kelly_fraction` (in (0, 1])")
	p.add_argument("--provider", choices=["auto", "ibkr", "yfinance"], default="auto",
		help="Market-data provider (default: auto = try IBKR, fall back to yfinance)")
	p.add_argument("--ibkr-host", default=config.IBKR_HOST,
		help=f"IBKR TWS/Gateway host (default: {config.IBKR_HOST})")
	p.add_argument("--ibkr-port", type=int,
		help=f"IBKR TWS/Gateway port (default: try {', '.join(map(str, config.IBKR_PORTS))})")
	p.add_argument("--ibkr-client-id", type=int, default=config.IBKR_CLIENT_ID,
		help=f"IBKR API clientId (default: {config.IBKR_CLIENT_ID})")
	p.add_argument("--verbose", "-v", action="store_true", help="Enable debug logging")


def _run_init(args: argparse.Namespace) -> int:
	_setup_logging(getattr(args, "verbose", False))
	try:
		snapshot = accounts.load(args.account)
	except FileNotFoundError as exc:
		print(f"error: {exc}", file=sys.stderr)
		return 1

	# Pre-fetch spots for option-only underlyings so the template ships with
	# real prices instead of `?` placeholders.
	spots: dict[str, float] = {}
	option_only = _option_only_underlyings(snapshot)
	if option_only and not getattr(args, "no_spot_fetch", False):
		from kellyfolio.data.providers import Instrument, fetch_spots
		try:
			provider, _ = _select_provider(args)
		except ConnectionError as exc:
			print(f"warning: could not connect to market data ({exc}); skipping spot fetch", file=sys.stderr)
			provider = None
		if provider is not None:
			try:
				spots, fb = fetch_spots(provider, [
					Instrument(ticker=t, exchange=exch, currency=curr)
					for t, exch, curr in option_only
				])
			finally:
				providers.close(provider)
			if spots:
				print(f"fetched spot for {len(spots)} option-only underlying(s)", file=sys.stderr)
			if fb:
				print(f"  via yfinance fallback: {', '.join(fb)}", file=sys.stderr)

	out_path = args.out or (config.DATA_DIR / "views.yaml.template")
	out = views_store.write_template(snapshot, out_path, spots=spots)
	live = config.DATA_DIR / "views.yaml"
	print(f"wrote template -> {out}")
	print(f"  underlyings : {len({p.underlying for p in snapshot.positions})}")
	print(f"  positions   : {len(snapshot.positions)}")
	print(f"  total NAV   : ${snapshot.total_nav:,.0f}")
	print(
		f"\nNext: copy it to {live}, fill in your scenarios, then run "
		f"`kellyfolio portfolio`.\n"
		f"  (the template is a starting point; `portfolio run` reads {live})"
	)
	return 0


def _option_only_underlyings(snapshot) -> list[tuple[str, str, str]]:
	"""Return (ticker, exchange, currency) for underlyings held only via options.

	The account snapshot stores exchange/currency on the option contract, not
	the underlying, so the best guess is ('', base currency) — provider symbol
	resolution handles the routing.
	"""
	from kellyfolio.models import OptionPosition, StockPosition
	stock_tickers = {p.underlying for p in snapshot.positions if isinstance(p, StockPosition)}
	out: list[tuple[str, str, str]] = []
	seen: set[str] = set()
	for p in snapshot.positions:
		if isinstance(p, OptionPosition) and p.underlying not in stock_tickers and p.underlying not in seen:
			seen.add(p.underlying)
			out.append((p.underlying, "", "USD"))
	return out


def _run(args: argparse.Namespace) -> int:
	_setup_logging(getattr(args, "verbose", False))

	views_path = getattr(args, "views", None) or views_store.default_path()
	if not views_path.exists():
		print(
			f"error: {views_path} not found.\n"
			f"hint: run `kellyfolio portfolio init` to scaffold one from your latest account snapshot.",
			file=sys.stderr,
		)
		return 1

	try:
		snapshot = accounts.load(getattr(args, "account", None))
		views = views_store.load(views_path)
	except (FileNotFoundError, ValueError) as exc:
		print(f"error: {exc}", file=sys.stderr)
		return 1

	_apply_cli_overrides(views, args)

	try:
		provider, provider_name = _select_provider(args)
	except ConnectionError as exc:
		print(f"error: {exc}", file=sys.stderr)
		return 1
	print(f"using market data: {provider_name}", file=sys.stderr)

	try:
		allocation = engine.run(snapshot, views, provider)
	except engine.MissingViewError as exc:
		print(
			f"error: {exc}\n"
			f"hint: add scenarios in views.yaml or pass --missing-view {{hold|passive|skip}}",
			file=sys.stderr,
		)
		return 2
	finally:
		providers.close(provider)

	text = report.render(allocation)
	print(text)

	if getattr(args, "output", None):
		args.output.write_text(text + "\n", encoding="utf-8")
		print(f"\nReport written to {args.output}")
	return 0


def _select_provider(args: argparse.Namespace):
	return providers.select(
		getattr(args, "provider", "auto"),
		host=getattr(args, "ibkr_host", None),
		port=getattr(args, "ibkr_port", None),
		client_id=getattr(args, "ibkr_client_id", None),
	)


def _apply_cli_overrides(views, args) -> None:
	if getattr(args, "missing_view", None):
		views.missing_view = args.missing_view
	if getattr(args, "kelly_fraction", None) is not None:
		views.kelly_fraction = args.kelly_fraction


def _setup_logging(verbose: bool) -> None:
	level = logging.DEBUG if verbose else logging.WARNING
	logging.basicConfig(level=level, format="%(levelname)s %(name)s: %(message)s")


def _run_explain(args: argparse.Namespace) -> int:
	"""Pure-math derivation for one ticker — no live market data required."""
	import math

	from kellyfolio.models import OptionPosition, StockPosition

	views_path = getattr(args, "views", None) or views_store.default_path()
	if not views_path.exists():
		print(f"error: {views_path} not found", file=sys.stderr)
		return 1
	try:
		snapshot = accounts.load(getattr(args, "account", None))
		views = views_store.load(views_path)
	except (FileNotFoundError, ValueError) as exc:
		print(f"error: {exc}", file=sys.stderr)
		return 1

	cfg = views.global_config()
	ticker = args.ticker
	view = next((u for u in views.underlyings if u.ticker == ticker), None)
	positions = [p for p in snapshot.positions if p.underlying == ticker]

	print(f"=== explain {ticker} (as of {snapshot.as_of}, T_rebal {cfg.rebalance_horizon_days}d) ===\n")

	if view is None:
		print(f"No view in {views_path} for {ticker}.")
	else:
		print(f"View type:    {view.view_type}")
		stock_spot = next(
			(p.current_price for p in positions if isinstance(p, StockPosition)), None,
		)
		spot = stock_spot if stock_spot is not None else view.current_price
		if spot is None:
			# Fall back to yfinance — explain shouldn't need a TWS connection.
			from kellyfolio.data.providers import Instrument, YFinanceProvider
			fetched = YFinanceProvider().spot([
				Instrument(ticker=ticker, exchange=view.exchange or "", currency=view.currency or "USD")
			])
			spot = fetched.get(ticker)
		if spot is None:
			print("Spot:         (unavailable; add current_price to views.yaml)")
			return 1
		print(f"Spot:         {spot}")
		if view.view_type == "continuous":
			print(f"View horizon: {view.view_horizon}")
			print("Scenarios:")
			lrs = []
			for s in (view.scenarios or []):
				lr = math.log(s.price / spot)
				lrs.append((s.p, lr))
				name = s.name or "-"
				print(f"  {name:>6}  p={s.p:.2f}  price={s.price:>8.2f}  log-return={lr*100:+.2f}%")
			mu = sum(p * r for p, r in lrs)
			var = sum(p * (r - mu) ** 2 for p, r in lrs)
			sig = math.sqrt(var)
			view_days = (view.view_horizon - snapshot.as_of).days
			print(f"\nView-horizon moments ({view_days}d):")
			print(f"  mu  = {mu*100:+.2f}%")
			print(f"  sig = {sig*100:+.2f}%")
			skew = exkurt = 0.0
			if sig > 0:
				skew = sum(p * (r - mu) ** 3 for p, r in lrs) / sig ** 3
				exkurt = sum(p * (r - mu) ** 4 for p, r in lrs) / sig ** 4 - 3.0
				print(f"  skew = {skew:+.3f}   excess kurtosis = {exkurt:+.3f}")
			scale = cfg.rebalance_horizon_days / view_days
			print(f"\nScaled to T_rebal ({cfg.rebalance_horizon_days}d):")
			print(f"  mu_T  = {mu*scale*100:+.2f}%")
			print(f"  sig_T = {sig*math.sqrt(scale)*100:+.2f}%")
			if cfg.view_shape_scaling == "cumulant" and scale > 0:
				print(
					f"  skew_T = {skew/math.sqrt(scale):+.3f}   "
					f"exkurt_T = {exkurt/scale:+.3f}   (cumulant scaling)"
				)
			else:
				print("  skew/exkurt passed through unscaled (view_shape_scaling: none)")
			print(f"  sampled as: {cfg.effective_distribution()}")
		else:
			print(
				f"  Step-by-step derivation is shown for continuous views; this is a "
				f"{view.view_type} view — see its scenarios in views.yaml or the Views tab."
			)

	if positions:
		print("\nCurrent positions:")
		for p in positions:
			pct = p.value_base / snapshot.total_nav * 100
			if isinstance(p, OptionPosition):
				print(
					f"  {p.id:<24} option {p.option_type} {p.strike:g} "
					f"{p.expiration} x {p.qty:g}  ${p.value_base:,.0f}  ({pct:.2f}% NAV)"
				)
			else:
				print(f"  {p.id:<24} stock x {p.qty:g} @ {p.current_price:g}  "
					f"${p.value_base:,.0f}  ({pct:.2f}% NAV)")
	else:
		print("\nNo positions on this underlying.")
	return 0
