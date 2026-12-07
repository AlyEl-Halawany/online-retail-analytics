"""Landing zone: bytes in, unchanged, keyed by their hash.

The rule from the plan is that a source file is never edited and never trusted
to be the same twice. Everything downstream is derived from the landed copy,
and the copy is addressed by its SHA-256, so "have I seen this file" is a
directory listing rather than a database question.

The extract ships as a workbook. Reading a million rows out of xlsx takes about
forty seconds, which is fine once and unacceptable on every run, so the workbook
is projected to a canonical CSV once per hash and the CSV is what the loader
reads. The projection is deterministic: same bytes in, same CSV out, same hash.
"""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from ..config import Paths
from .schema import CONTRACT_COLUMNS, FIRST_DATA_ROW, REQUIRED_COLUMNS, SOURCE_COLUMNS

ROWS_FILENAME = "rows.csv"
MANIFEST_FILENAME = "manifest.txt"


class LandingError(RuntimeError):
    """The source could not be landed or read."""


@dataclass(frozen=True)
class LandedSource:
    sha256: str
    directory: Path
    source_path: Path
    rows_path: Path
    sheets: tuple[str, ...]

    @property
    def name(self) -> str:
        return self.source_path.name


def sha256_of(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def land(path: Path, paths: Paths) -> LandedSource:
    """Copy ``path`` into the landing zone under its hash and return a handle.

    Landing twice is a no-op beyond re-verifying the hash: the copy is
    content-addressed, so the same bytes cannot produce two landing directories.
    """
    path = Path(path)
    if not path.exists():
        raise LandingError(f"source file not found: {path}")

    digest = sha256_of(path)
    directory = paths.landing / digest
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / path.name
    if not target.exists():
        shutil.copy2(path, target)

    rows_path = directory / ROWS_FILENAME
    if not rows_path.exists():
        _project(directory, target, rows_path)

    manifest = directory / MANIFEST_FILENAME
    sheets = _sheets_from_manifest(manifest)
    return LandedSource(
        sha256=digest,
        directory=directory,
        source_path=target,
        rows_path=rows_path,
        sheets=sheets,
    )


def _project(directory: Path, source: Path, rows_path: Path) -> None:
    """Project the workbook to one canonical CSV plus a manifest."""
    if source.suffix.lower() not in (".xlsx", ".xlsm"):
        frame = pd.read_csv(source, dtype=str)
        if {"source_sheet", "source_row_no", *CONTRACT_COLUMNS}.issubset(frame.columns):
            # Already projected: a CSV extract in the contract's own shape needs
            # no work, only a copy under the content address.
            frame.to_csv(rows_path, index=False)
            _write_manifest(directory, sheets=tuple(sorted(frame["source_sheet"].unique())), rows=len(frame))
            return
        _check_columns(frame.columns)
        frame.to_csv(rows_path, index=False)
        _write_manifest(directory, sheets=("csv",), rows=len(frame))
        return

    workbook = pd.ExcelFile(source, engine="openpyxl")
    frames = []
    for sheet in workbook.sheet_names:
        raw = workbook.parse(sheet)
        _check_columns(raw.columns)
        frame = raw.rename(columns=SOURCE_COLUMNS)[list(CONTRACT_COLUMNS)].copy()
        frame.insert(0, "source_sheet", sheet)
        frame.insert(1, "source_row_no", range(FIRST_DATA_ROW, FIRST_DATA_ROW + len(frame)))
        frames.append(frame)
    combined = pd.concat(frames, ignore_index=True)
    combined.to_csv(rows_path, index=False)
    _write_manifest(directory, sheets=tuple(workbook.sheet_names), rows=len(combined))


def _check_columns(columns) -> None:
    missing = [c for c in REQUIRED_COLUMNS if c not in columns]
    if missing:
        raise LandingError(f"source is missing required columns: {missing}")


def _write_manifest(directory: Path, *, sheets: tuple[str, ...], rows: int) -> None:
    (directory / MANIFEST_FILENAME).write_text(
        f"sheets={'|'.join(sheets)}\nrows={rows}\n", encoding="utf-8"
    )


def _sheets_from_manifest(manifest: Path) -> tuple[str, ...]:
    if not manifest.exists():
        return ()
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if line.startswith("sheets="):
            return tuple(line.split("=", 1)[1].split("|"))
    return ()


def read_rows(landed: LandedSource) -> pd.DataFrame:
    """Read the landed rows with the source's own dtypes preserved.

    Everything that is not a number is read as text: stock codes lose leading
    zeros and customer IDs become floats under dtype inference, and both of
    those are identity, so they are never inferred.
    """
    frame = pd.read_csv(
        landed.rows_path,
        dtype={
            "invoice_no": "string",
            "stock_code": "string",
            "description": "string",
            "customer_id": "string",
            "country": "string",
            "source_sheet": "string",
        },
    )
    return frame
