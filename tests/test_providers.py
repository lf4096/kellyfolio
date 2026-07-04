"""Provider symbol mapping, fetch_spots fallback, and IBKR mocking."""

from unittest import mock

import pytest

from kellyfolio.data.providers import (
	Instrument,
	YFinanceProvider,
	fetch_spots,
)
from kellyfolio.data.providers.yahoo import to_yf_symbol


# --- to_yf_symbol -----------------------------------------------------------


@pytest.mark.parametrize("ticker,expected", [
	("100", "0100.HK"),
	("700", "0700.HK"),
	("9988", "9988.HK"),
	("3", "0003.HK"),
])
def test_yf_symbol_hk_pads_to_four_digits(ticker, expected):
	assert to_yf_symbol(Instrument(ticker=ticker, exchange="SEHK")) == expected


def test_yf_symbol_sgx():
	assert to_yf_symbol(Instrument(ticker="ABC", exchange="SGX")) == "ABC.SI"


def test_yf_symbol_us_passthrough():
	assert to_yf_symbol(Instrument(ticker="GOOG", exchange="NASDAQ")) == "GOOG"


def test_yf_symbol_dotted_to_dash():
	# BRK.B → BRK-B (yfinance convention for class shares).
	assert to_yf_symbol(Instrument(ticker="BRK.B", exchange="NYSE")) == "BRK-B"


def test_yf_symbol_space_to_dash():
	assert to_yf_symbol(Instrument(ticker="BRK B", exchange="NYSE")) == "BRK-B"


def test_yf_symbol_unknown_exchange_passthrough():
	assert to_yf_symbol(Instrument(ticker="X", exchange="WHATEVER")) == "X"


def test_yf_symbol_non_numeric_hk():
	# Non-numeric HK ticker keeps the .HK suffix without zero-padding.
	assert to_yf_symbol(Instrument(ticker="HSBC", exchange="SEHK")) == "HSBC.HK"


# --- fetch_spots ------------------------------------------------------------


class _PartialProvider:
	"""Returns spot only for some tickers, omitting the rest."""

	def __init__(self, available: dict[str, float]):
		self._available = available

	def history(self, instruments, days):
		return None

	def spot(self, instruments):
		return {i.ticker: self._available[i.ticker] for i in instruments if i.ticker in self._available}


def test_fetch_spots_empty_returns_empty():
	out, fb = fetch_spots(_PartialProvider({}), [])
	assert out == {} and fb == []


def test_fetch_spots_no_fallback_when_primary_is_yfinance():
	# If the primary IS YFinance, the fallback branch must be skipped so we
	# don't double-call yfinance for the same tickers.
	yf = YFinanceProvider()
	with mock.patch.object(YFinanceProvider, "spot", return_value={}) as mock_spot:
		out, fb = fetch_spots(yf, [Instrument(ticker="A", exchange="NASDAQ")])
	# spot() should be called exactly once: by the primary, not by a fallback.
	assert mock_spot.call_count == 1
	assert fb == []
	assert out == {}


def test_fetch_spots_falls_back_for_missing_tickers():
	primary = _PartialProvider({"A": 100.0})
	# Patch the class method so the fallback's `YFinanceProvider().spot()` lands
	# here without breaking the isinstance check in `fetch_spots`.
	with mock.patch.object(YFinanceProvider, "spot", return_value={"B": 200.0}):
		out, fb = fetch_spots(primary, [
			Instrument(ticker="A", exchange="NASDAQ"),
			Instrument(ticker="B", exchange="NASDAQ"),
		])
	assert out == {"A": 100.0, "B": 200.0}
	assert fb == ["B"]


def test_fetch_spots_fallback_reports_only_filled_tickers():
	primary = _PartialProvider({})
	with mock.patch.object(YFinanceProvider, "spot", return_value={"B": 50.0}):
		out, fb = fetch_spots(primary, [
			Instrument(ticker="B", exchange="NASDAQ"),
			Instrument(ticker="C", exchange="NASDAQ"),
		])
	assert out == {"B": 50.0}
	assert fb == ["B"]


# --- IbkrProvider (mocked) --------------------------------------------------


def _make_mock_ticker(price: float):
	"""Build a fake ib_async Ticker whose marketPrice() returns the given value."""
	tk = mock.MagicMock()
	tk.marketPrice = mock.MagicMock(return_value=price)
	return tk


@mock.patch("kellyfolio.data.providers.ibkr.IB")
def test_ibkr_spot_returns_market_price(mock_ib_cls):
	from kellyfolio.data.providers.ibkr import IbkrProvider

	mock_ib = mock_ib_cls.return_value
	mock_ib.client.serverVersion.return_value = 178
	# qualifyContracts mutates contracts in place to set conid; the returned
	# list only needs to be truthy.
	def qualify(*contracts):
		for c in contracts:
			c.conId = 4391
		return list(contracts)
	mock_ib.qualifyContracts.side_effect = qualify
	mock_ib.reqTickers.return_value = [_make_mock_ticker(123.4)]

	provider = IbkrProvider(port=7777, timeout=1.0)
	result = provider.spot([Instrument(ticker="NVDA", exchange="NASDAQ", currency="USD")])
	assert result == {"NVDA": 123.4}

	# Verify the contract sent to qualify had US routing via SMART.
	args, _ = mock_ib.qualifyContracts.call_args
	assert args[0].exchange == "SMART"
	assert args[0].symbol == "NVDA"


@mock.patch("kellyfolio.data.providers.ibkr.IB")
def test_ibkr_spot_skips_unqualifiable_contracts(mock_ib_cls):
	from kellyfolio.data.providers.ibkr import IbkrProvider

	mock_ib = mock_ib_cls.return_value
	mock_ib.client.serverVersion.return_value = 178
	# qualifyContracts returns empty: contracts not qualified.
	mock_ib.qualifyContracts.return_value = []
	mock_ib.reqTickers.return_value = []

	provider = IbkrProvider(port=7777, timeout=1.0)
	result = provider.spot([Instrument(ticker="UNKNOWN", exchange="NASDAQ", currency="USD")])
	assert result == {}


@mock.patch("kellyfolio.data.providers.ibkr.IB")
def test_ibkr_spot_routes_hk_to_sehk(mock_ib_cls):
	from kellyfolio.data.providers.ibkr import IbkrProvider

	mock_ib = mock_ib_cls.return_value
	mock_ib.client.serverVersion.return_value = 178
	def qualify(*cs):
		for c in cs:
			c.conId = 1234
		return list(cs)
	mock_ib.qualifyContracts.side_effect = qualify
	mock_ib.reqTickers.return_value = [_make_mock_ticker(50.0)]

	provider = IbkrProvider(port=7777, timeout=1.0)
	provider.spot([Instrument(ticker="700", exchange="SEHK", currency="HKD")])
	args, _ = mock_ib.qualifyContracts.call_args
	# HK uses native SEHK routing, not SMART.
	assert args[0].exchange == "SEHK"
	assert args[0].currency == "HKD"
