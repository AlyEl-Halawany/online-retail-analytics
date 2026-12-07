"""Fact identity.

Two levels, and the difference between them is the whole append-only design:

``fact_key``
    What the fact *is*: the invoice and the line number inside it. Stable
    across files, so a corrected line in a later file lands on the same key as
    the line it corrects.
``fact_id``
    What the fact *was asserted by*: the key plus the hash of the source file
    that carried it. Re-running the same file produces the same ids, which is
    why a retry cannot create a new fact.

A fact read back through ``fact_current`` is the row with the latest
``recorded_at`` for its key. Nothing is ever updated in place.
"""

from __future__ import annotations

import hashlib

import pandas as pd


def fact_key(invoice_no: str, source_line_no: int) -> str:
    """The line's identity, readable on purpose.

    A hash would hide the one thing a person debugging a duplicate needs to see:
    which invoice and which line inside it. Nothing security-sensitive is in it,
    and it is short enough to index.
    """
    return f"{invoice_no}#{int(source_line_no)}"


def fact_id(key: str, source_sha256: str) -> str:
    payload = f"{key}\x1f{source_sha256}".encode("utf-8")
    return hashlib.blake2b(payload, digest_size=20).hexdigest()


def attach_identity(frame: pd.DataFrame, source_sha256: str) -> pd.DataFrame:
    """Add ``fact_key`` and ``fact_id`` to a transformed frame."""
    out = frame.copy()
    keys = (
        out["invoice_no"].astype("string")
        + "#"
        + out["source_line_no"].astype("string")
    )
    out["fact_key"] = keys
    out["fact_id"] = [fact_id(k, source_sha256) for k in keys]
    if out["fact_key"].duplicated().any():
        duplicates = int(out["fact_key"].duplicated().sum())
        raise AssertionError(
            f"{duplicates} fact keys collide inside one file; line numbering is not stable"
        )
    return out
