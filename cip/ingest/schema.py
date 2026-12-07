"""The source contract for the UCI Online Retail II extract.

The file is two worksheets with identical columns. The column names differ in
casing and spacing from anything a database wants, so the contract names them
once and every later stage uses the contract names.

Nothing here interprets a value. Interpretation is the transforms' job, and
each transform is named so its effect can be read off the run ledger.
"""

from __future__ import annotations

#: Source column -> contract column.
SOURCE_COLUMNS: dict[str, str] = {
    "Invoice": "invoice_no",
    "StockCode": "stock_code",
    "Description": "description",
    "Quantity": "quantity",
    "InvoiceDate": "invoice_ts",
    "Price": "unit_price",
    "Customer ID": "customer_id",
    "Country": "country",
}

CONTRACT_COLUMNS: tuple[str, ...] = tuple(SOURCE_COLUMNS.values())

#: Columns that must be present, in this order, for a file to be readable.
REQUIRED_COLUMNS: tuple[str, ...] = tuple(SOURCE_COLUMNS)

#: Date format in the extract: day-first, minute precision, no timezone.
#: The retailer's clock is the business clock; the platform never guesses a
#: timezone for it, so ``business_ts`` stays naive and ``business_date`` is its
#: date part.
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

#: The extraction row number is 1-based and includes the header, so the first
#: data row is row 2. Preserved so a quarantined row can be found in the file.
FIRST_DATA_ROW = 2

#: Source provenance attached to every fact. The two worksheets are separate
#: deliveries of overlapping periods; the loader must not care which one a row
#: came from, but it records it.
DATASET_NAME = "online_retail_ii"
