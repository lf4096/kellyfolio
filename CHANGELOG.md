# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/) and the project adheres to [Semantic Versioning](https://semver.org/).

## [0.1.0] — 2026-07-04

Initial open-source release.

### Added

- **Views**: `continuous` / `event` / `composite` price-probability scenarios per underlying in `views.yaml`, with probability renormalization and validation.
- **Simulation**: correlated Monte Carlo over terminal prices; marginals matched to scenario skew/kurtosis via Johnson SU/SB (exact, with analytic SU moments), Cornish-Fisher (approximate) or plain lognormal; optional cumulant scaling of view shape to the rebalance horizon.
- **Correlation**: historical estimate with Ledoit-Wolf constant-correlation shrinkage (closed-form intensity), PSD repair, user pair overrides.
- **Options**: Black-Scholes pricing/greeks, implied vol reverse-solved from market marks, full non-linear payoff distributions in the optimizer.
- **Optimizer**: fractional-Kelly SLSQP maximizing E[ln(1+w·r)] with hard, reachable caps — per-position weight, gross leverage, and optional per-underlying delta-adjusted exposure; ruin-safe objective with a gradient-consistent linear-extended log floor.
- **Data**: IBKR Flex Web Service account snapshots; TWS/IB Gateway live spots with yfinance fallback.
- **Interfaces**: CLI (`pull-account`, `portfolio init|run|explain`, `serve`) and a React web UI (dashboard, views editor with fitted-density charts, runs, explain, settings) with light/dark themes.
- **Configuration**: environment-driven (`KELLYFOLIO_*`) with a committed `.env.example` template; secrets never leave the server.
