"""CLI argument validation."""

import argparse

import pytest

from kellyfolio.cli.portfolio import _unit_fraction


def test_unit_fraction_accepts_valid_range():
	assert _unit_fraction("0.4") == 0.4
	assert _unit_fraction("1") == 1.0
	assert _unit_fraction("0.001") == 0.001


@pytest.mark.parametrize("bad", ["0", "-0.2", "1.5", "2", "abc", ""])
def test_unit_fraction_rejects_out_of_range_or_nonnumeric(bad):
	# Rejected up front at argparse time, before the provider connects — so a
	# typo like `--kelly-fraction 0` fails fast instead of surfacing a pydantic
	# ValidationError deep inside the run.
	with pytest.raises(argparse.ArgumentTypeError):
		_unit_fraction(bad)
