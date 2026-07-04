"""Run-manager id generation and the path-traversal guard."""

from kellyfolio.server import runs


def test_new_run_id_matches_guard_and_is_timestamp_prefixed():
	rid = runs._new_run_id()
	assert runs.RUN_ID_RE.fullmatch(rid), rid
	# YYYYMMDDThhmmssSSS-xxxx → the date/time prefix makes a lexicographic sort
	# chronological, matching the on-disk filename ordering.
	assert rid[:8].isdigit() and rid[8] == "T"


def test_new_run_id_is_unique_within_a_millisecond():
	# The random suffix guarantees uniqueness even when two runs start in the
	# same millisecond, so neither overwrites the other's <id>.json.
	ids = {runs._new_run_id() for _ in range(200)}
	assert len(ids) == 200


def test_run_id_guard_accepts_legacy_and_blocks_traversal():
	# Legacy 12-hex ids (pre-existing run files) remain viewable.
	assert runs.RUN_ID_RE.fullmatch("03dedf1efb5f")
	# Path-traversal / injection attempts are rejected.
	for bad in ("../etc/passwd", "foo/bar", "..", "", "a" * 60, "20260704T1-9f3a"):
		assert not runs.RUN_ID_RE.fullmatch(bad), bad
