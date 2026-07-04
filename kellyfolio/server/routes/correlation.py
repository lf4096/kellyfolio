"""Historical correlation matrix for the current view underlyings.

This is the reference an empty override cell falls back to: the sample
(Ledoit-Wolf shrunk) correlation estimated from price history. Computed on
demand because it requires a market-data history fetch.
"""

from __future__ import annotations

import numpy as np
from fastapi import APIRouter, HTTPException, Query

from kellyfolio.core import correlate
from kellyfolio.data import providers
from kellyfolio.data import views as views_store
from kellyfolio.data.providers.base import Instrument

router = APIRouter(tags=["correlation"])


@router.get("/correlation")
def get_correlation(provider: str = Query("yfinance")) -> dict:
	views = views_store.try_load()
	if views is None or not views.underlyings:
		raise HTTPException(status_code=404, detail="no views / underlyings to correlate")

	cfg = views.global_config()
	tickers = [u.ticker for u in views.underlyings]
	instruments = [
		Instrument(ticker=u.ticker, exchange=u.exchange or "", currency=u.currency or "USD")
		for u in views.underlyings
	]

	prov, label = providers.select(provider)
	try:
		prices = prov.history(instruments, cfg.history_days)
	finally:
		providers.close(prov)

	corr = correlate.historical_correlation(prices, tickers)
	cond = correlate.condition_number(corr)
	n = len(tickers)

	# Tickers with no usable history collapse to an identity row (uncorrelated).
	uncorrelated = [
		t for i, t in enumerate(tickers)
		if all(abs(float(corr[i, j])) < 1e-9 for j in range(n) if j != i)
	]

	return {
		"tickers": tickers,
		"matrix": [[round(float(corr[i, j]), 4) for j in range(n)] for i in range(n)],
		"condition": None if not np.isfinite(cond) else round(float(cond), 1),
		"uncorrelated": uncorrelated,
		"provider": label,
		"history_days": cfg.history_days,
	}
