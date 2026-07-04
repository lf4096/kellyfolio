# Contributing to kellyfolio

Thanks for your interest! Bug reports, fixes and focused features are welcome.

## Development setup

```sh
uv sync                                  # Python deps + editable install
cd web && npm install                    # frontend deps (only for UI work)
```

Run everything:

```sh
uv run pytest                            # Python test suite
cd web && npm run typecheck              # TypeScript
cd web && npm run build                  # production build must stay green
```

## Ground rules

- **Tests come with the change.** Quant-core changes (`kellyfolio/core/`) need a test that pins the mathematical property being added or fixed, not just the code path.
- **Keep layers separate.** `core/` is pure math with no I/O; `data/` owns all I/O; `cli/` and `server/` are thin interfaces over `engine`. New broker or data-source integrations belong under `data/providers/`.
- **No secrets, no personal data.** Runtime config is environment-driven (`KELLYFOLIO_*`, see `.env.example`); nothing under `data/` is ever committed. PRs containing tokens, account ids or real position data will be closed.
- **Style**: match the surrounding code. Comments explain *why*, not *what*. English everywhere.
- **Model changes need a design note.** If you change the methodology (distribution fitting, scaling rules, optimizer constraints), update [docs/design.md](docs/design.md) in the same PR — including the "known approximations" section if your change adds one.

## Reporting bugs

Include the command or endpoint, the full error output, and — for allocation oddities — an anonymized `views.yaml` plus a synthetic account snapshot that reproduces the issue (never post your real one).

## License

By contributing you agree that your contributions are licensed under the [Apache License 2.0](LICENSE).
