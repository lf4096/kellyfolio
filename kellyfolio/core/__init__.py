"""Quant core: pure math, no I/O.

Modules:

* ``shape``     — moment-matching transforms (Johnson SU/SB, Cornish-Fisher)
* ``simulate``  — correlated Monte Carlo terminal prices
* ``correlate`` — historical correlation with Ledoit-Wolf shrinkage
* ``options``   — Black-Scholes pricing, greeks, implied vol
* ``payoff``    — per-position return distributions at the rebalance horizon
* ``optimize``  — numerical fractional-Kelly solve (SLSQP)
"""
