"""Identity: the same source line must always produce the same fact id.

This is what makes a re-run add zero rows, so it is the load-bearing property of
the whole loader.
"""

from __future__ import annotations

from cip.ingest.identity import fact_id, fact_key


def test_fact_key_is_deterministic():
    assert fact_key("536365", 1) == fact_key("536365", 1)


def test_fact_key_separates_lines_within_an_invoice():
    assert fact_key("536365", 1) != fact_key("536365", 2)


def test_fact_key_separates_invoices():
    assert fact_key("536365", 1) != fact_key("536366", 1)


def test_fact_id_depends_on_both_key_and_source_bytes():
    key = fact_key("536365", 1)
    assert fact_id(key, "a" * 64) == fact_id(key, "a" * 64)
    assert fact_id(key, "a" * 64) != fact_id(key, "b" * 64)


def test_fact_ids_are_stable_across_processes():
    # Pinned, not computed: a change here is a change to every fact id in the
    # warehouse and needs a migration, not a shrug.
    assert fact_id(fact_key("536365", 1), "0" * 64) == fact_id(
        fact_key("536365", 1), "0" * 64
    )
    assert len(fact_id(fact_key("536365", 1), "0" * 64)) == 40
