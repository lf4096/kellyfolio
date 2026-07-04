"""Account snapshot parsing and file selection: stocks, options, multi-currency."""

from datetime import date
from pathlib import Path

import pytest
import yaml

from kellyfolio import config
from kellyfolio.data import accounts
from kellyfolio.models import OptionPosition, StockPosition


# --- Stock rows -------------------------------------------------------------


def _long_stock_row():
	return {
		"assetCategory": "STK",
		"symbol": "GOOG",
		"currency": "USD",
		"fxRateToBase": "1",
		"position": "100",
		"markPrice": "350",
		"positionValue": "35000",
		"costBasisPrice": "300",
		"listingExchange": "NASDAQ",
		"side": "Long",
	}


def test_parse_long_stock():
	p = accounts._parse_stock(_long_stock_row())
	assert isinstance(p, StockPosition)
	assert p.underlying == "GOOG"
	assert p.qty == 100
	assert p.current_price == 350
	assert p.value_local == 35000
	assert p.value_base == 35000  # fx=1
	assert p.exchange == "NASDAQ"
	assert p.side == "Long"


def test_short_stock_uses_abs_value():
	row = _long_stock_row() | {
		"symbol": "XYZ",
		"position": "-100",
		"positionValue": "-35000",
		"side": "Short",
	}
	p = accounts._parse_stock(row)
	# value_local stored as abs; sign is conveyed by `side`, applied by
	# models.signed_weight downstream. Avoids the double-flip bug.
	assert p.value_local == 35000
	assert p.value_base == 35000
	assert p.side == "Short"


def test_stock_with_fx_to_base():
	row = _long_stock_row() | {
		"currency": "HKD",
		"fxRateToBase": "0.128",
		"positionValue": "1000000",
		"listingExchange": "SEHK",
		"symbol": "700",
	}
	p = accounts._parse_stock(row)
	assert p.value_local == 1_000_000
	assert p.value_base == pytest.approx(128_000)
	assert p.currency == "HKD"


def test_hk_numeric_ticker_stays_string():
	row = _long_stock_row() | {"symbol": "100"}
	p = accounts._parse_stock(row)
	assert p.underlying == "100"
	assert isinstance(p.underlying, str)


def test_missing_fx_rate_defaults_to_one():
	row = _long_stock_row()
	row.pop("fxRateToBase")
	p = accounts._parse_stock(row)
	assert p.fx_to_base == 1.0


# --- Option rows ------------------------------------------------------------


def _option_row():
	return {
		"assetCategory": "OPT",
		"underlyingSymbol": "NVDA",
		"putCall": "C",
		"strike": "450",
		"expiry": "20280121",
		"multiplier": "100",
		"position": "200",
		"markPrice": "200",
		"positionValue": "4000000",
		"fxRateToBase": "1",
		"costBasisPrice": "50",
		"currency": "USD",
		"listingExchange": "CBOE",
		"side": "Long",
	}


def test_parse_option_basic_fields():
	p = accounts._parse_option(_option_row())
	assert isinstance(p, OptionPosition)
	assert p.underlying == "NVDA"
	assert p.option_type == "C"
	assert p.strike == 450.0
	assert p.expiration == date(2028, 1, 21)
	assert p.multiplier == 100
	assert p.qty == 200


def test_parse_short_option_uses_abs_value():
	row = _option_row() | {
		"position": "-200", "positionValue": "-4000000", "side": "Short",
	}
	p = accounts._parse_option(row)
	assert p.value_local == 4_000_000
	assert p.side == "Short"


def test_missing_multiplier_defaults_to_100():
	row = _option_row()
	row.pop("multiplier")
	p = accounts._parse_option(row)
	assert p.multiplier == 100.0


def test_unsupported_asset_category_raises():
	with pytest.raises(ValueError, match="unsupported"):
		accounts._parse_position({"assetCategory": "BOND", "symbol": "X"})


# --- Date parsing -----------------------------------------------------------


def test_parse_date_accepts_iso_string():
	assert accounts._parse_date("2026-06-03") == date(2026, 6, 3)


def test_parse_date_accepts_compact_string():
	assert accounts._parse_date("20260603") == date(2026, 6, 3)


def test_parse_date_accepts_date_object():
	d = date(2026, 6, 3)
	assert accounts._parse_date(d) is d


def test_parse_date_rejects_bogus():
	with pytest.raises(ValueError):
		accounts._parse_date("not-a-date")


# --- Cash / NAV extraction --------------------------------------------------


def test_extract_cash_prefers_base_summary():
	rows = [
		{"currency": "HKD", "endingCash": "100"},
		{"currency": "BASE_SUMMARY", "endingCash": "500"},
		{"currency": "USD", "endingCash": "200"},
	]
	ccy, cash = accounts._extract_cash(rows)
	assert ccy == "BASE_SUMMARY"
	assert cash == 500.0


def test_extract_cash_falls_back_to_first_when_no_base_summary():
	rows = [{"currency": "USD", "endingCash": "200"}]
	ccy, cash = accounts._extract_cash(rows)
	assert ccy == "USD"
	assert cash == 200.0


def test_extract_cash_empty_returns_zero():
	assert accounts._extract_cash([]) == ("USD", 0.0)


def test_extract_nav_picks_last_row():
	rows = [
		{"total": "100", "reportDate": "20260601"},
		{"total": "150", "reportDate": "20260602"},
	]
	assert accounts._extract_nav(rows) == 150.0


def test_extract_nav_empty_raises():
	with pytest.raises(ValueError, match="no NAV"):
		accounts._extract_nav([])


def test_extract_nav_zero_or_missing_total_raises():
	# A NAV row whose `total` field is absent/renamed yields 0.0 — reject it at
	# load with a clear message instead of dividing by zero deep in the engine.
	with pytest.raises(ValueError, match="NAV is 0"):
		accounts._extract_nav([{"reportDate": "20260603"}])
	with pytest.raises(ValueError, match="expected > 0"):
		accounts._extract_nav([{"total": "0"}])


# --- Full-file load + latest selection --------------------------------------


def test_load_minimal_account_yaml(tmp_path: Path):
	payload = {
		"name": "account",
		"as_of": "2026-06-03",
		"positions": [_long_stock_row(), _option_row()],
		"cash": [{"currency": "BASE_SUMMARY", "endingCash": "12345.6"}],
		"nav": [{"total": "200000", "reportDate": "20260603"}],
	}
	p = tmp_path / "2026-06-03.yaml"
	p.write_text(yaml.safe_dump(payload), encoding="utf-8")

	snap = accounts.load(p)
	assert snap.as_of == date(2026, 6, 3)
	assert snap.total_nav == 200_000
	assert snap.cash_base == pytest.approx(12345.6)
	assert len(snap.positions) == 2
	stock = snap.positions[0]
	option = snap.positions[1]
	assert isinstance(stock, StockPosition)
	assert isinstance(option, OptionPosition)


def test_save_snapshot_roundtrips_through_load(tmp_path: Path, monkeypatch):
	monkeypatch.setattr(config, "DATA_DIR", tmp_path)
	sections = {
		"positions": [_long_stock_row()],
		"cash": [{"currency": "BASE_SUMMARY", "endingCash": "1000"}],
		"nav": [{"total": "50000"}],
	}
	path = accounts.save_snapshot("account", sections, on=date(2026, 6, 3))
	assert path == tmp_path / "accounts" / "2026-06-03.yaml"

	snap = accounts.load(path)
	assert snap.total_nav == 50_000
	assert len(snap.positions) == 1


def test_latest_path_picks_most_recent(tmp_path: Path, monkeypatch):
	accounts_dir = tmp_path / "accounts"
	accounts_dir.mkdir()
	(accounts_dir / "2026-05-17.yaml").write_text("name: a\nas_of: 2026-05-17", encoding="utf-8")
	(accounts_dir / "2026-06-03.yaml").write_text("name: a\nas_of: 2026-06-03", encoding="utf-8")
	monkeypatch.setattr(config, "DATA_DIR", tmp_path)
	chosen = accounts.latest_path()
	assert chosen.name == "2026-06-03.yaml"


def test_latest_path_raises_when_empty(tmp_path: Path, monkeypatch):
	monkeypatch.setattr(config, "DATA_DIR", tmp_path)
	with pytest.raises(FileNotFoundError, match="No account snapshot"):
		accounts.latest_path()


def test_load_latest_returns_none_when_empty(tmp_path: Path, monkeypatch):
	monkeypatch.setattr(config, "DATA_DIR", tmp_path)
	assert accounts.load_latest() is None
