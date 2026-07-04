"""Command-line entry point.

To add a command, create a module under ``kellyfolio/cli/`` exposing
``add_parser(subparsers)`` (which sets a ``func`` default), then register it
in ``_COMMANDS`` below.
"""

import argparse

from kellyfolio.cli import portfolio, pull_account, serve

_COMMANDS = [pull_account, portfolio, serve]


def build_parser() -> argparse.ArgumentParser:
	parser = argparse.ArgumentParser(
		prog="kellyfolio",
		description="Kelly-optimal position sizing from price-probability views.",
	)
	subparsers = parser.add_subparsers(dest="command", required=True)
	for command in _COMMANDS:
		command.add_parser(subparsers)
	return parser


def main(argv: list[str] | None = None) -> int:
	args = build_parser().parse_args(argv)
	return args.func(args)
