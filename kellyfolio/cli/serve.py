"""`serve` command: run the web API (FastAPI via uvicorn).

The React frontend under ``web/`` is served separately during development
(``npm run dev``) and proxies ``/api`` to this server.
"""

import argparse

NAME = "serve"
HELP = "Run the web API server"


def add_parser(subparsers: argparse._SubParsersAction) -> None:
	parser = subparsers.add_parser(NAME, help=HELP, description=HELP)
	parser.add_argument("--host", default="127.0.0.1",
		help="Bind address (default: 127.0.0.1 — the API has no auth, do not expose it)")
	parser.add_argument("--port", type=int, default=8000)
	parser.add_argument("--reload", action="store_true", help="Auto-reload on code changes")
	parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
	import uvicorn

	uvicorn.run(
		"kellyfolio.server.app:app",
		host=args.host,
		port=args.port,
		reload=args.reload,
	)
	return 0
