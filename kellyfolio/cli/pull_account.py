"""`pull-account` command: pull an IBKR account snapshot and store it as YAML."""

import argparse
import sys

from kellyfolio import config
from kellyfolio.data import accounts, flex

NAME = "pull-account"
HELP = "Pull an IBKR account snapshot (positions + cash + NAV) to YAML"


def add_parser(subparsers: argparse._SubParsersAction) -> None:
	parser = subparsers.add_parser(NAME, help=HELP, description=HELP)
	parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
	try:
		token, query_id = config.flex_credentials()
	except RuntimeError as exc:
		print(f"error: {exc}", file=sys.stderr)
		return 1

	snapshot = flex.fetch_account_snapshot(token, query_id)
	path = accounts.save_snapshot("account", snapshot)

	print(f"Saved account snapshot -> {path}")
	print(f"  positions : {len(snapshot['positions'])}")
	for c in snapshot["cash"]:
		print(f"  cash      : {c.get('currency', '?'):<6} {c.get('endingCash', '?')}")
	if snapshot["nav"]:
		print(f"  NAV       : {snapshot['nav'][-1].get('total', '?')}")
	return 0
