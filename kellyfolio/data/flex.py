"""Pull an account snapshot from Interactive Brokers via the Flex Web Service.

Two-step protocol: SendRequest returns a reference code, then GetStatement
polls until IBKR has finished generating the report. A single Flex Query can
carry several sections (positions, cash, NAV) — they all come back at once.
"""

import time
import xml.etree.ElementTree as ET

import requests

from kellyfolio import config

# Flex Query section -> repeating XML element it produces.
_SECTIONS = {
	"positions": "OpenPosition",
	"cash": "CashReportCurrency",
	"nav": "EquitySummaryByReportDateInBase",
}


def _get(url: str, params: dict) -> ET.Element:
	resp = requests.get(url, params=params, timeout=30)
	resp.raise_for_status()
	return ET.fromstring(resp.text)


def _run_query(token: str, query_id: str) -> ET.Element:
	"""SendRequest then poll GetStatement; return the ready statement root."""
	root = _get(
		f"{config.FLEX_BASE_URL}/SendRequest",
		{"t": token, "q": query_id, "v": config.FLEX_API_VERSION},
	)
	if root.findtext("Status") != "Success":
		raise RuntimeError(f"SendRequest failed: {root.findtext('ErrorMessage')}")

	reference_code = root.findtext("ReferenceCode")
	statement_url = root.findtext("Url")

	for _ in range(config.FLEX_POLL_MAX_RETRIES):
		stmt = _get(
			statement_url,
			{"t": token, "q": reference_code, "v": config.FLEX_API_VERSION},
		)
		if stmt.find(".//FlexStatement") is not None:
			return stmt
		# 1019 = statement still being generated; anything else is fatal.
		if stmt.findtext("ErrorCode") == "1019":
			time.sleep(config.FLEX_POLL_INTERVAL_SECONDS)
			continue
		raise RuntimeError(f"GetStatement failed: {stmt.findtext('ErrorMessage')}")

	raise TimeoutError("Flex statement not ready after maximum retries")


def fetch_account_snapshot(token: str, query_id: str) -> dict:
	"""Return a single snapshot with positions, cash, NAV and account info.

	Sections are empty if the Flex Query does not include them.
	"""
	stmt = _run_query(token, query_id)
	snapshot: dict = {
		key: [el.attrib for el in stmt.iter(tag)]
		for key, tag in _SECTIONS.items()
	}

	account = stmt.find(".//AccountInformation")
	snapshot["account"] = dict(account.attrib) if account is not None else {}

	flex_statement = stmt.find(".//FlexStatement")
	snapshot["period_end"] = (
		flex_statement.get("toDate") if flex_statement is not None else None
	)
	return snapshot
