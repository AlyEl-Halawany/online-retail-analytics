"""The line-type rule, which decides what counts as revenue.

The audit found the old loader treating every row as a product sale. These
tests pin the classification that replaces it.
"""

from __future__ import annotations

import pytest

from cip.ingest.transforms import classify_stock_code


@pytest.mark.parametrize("code", ["22423", "85099B", "84879B", "10002", "20713"])
def test_merchandise_codes_are_products(code):
    assert classify_stock_code(code) == "product"


@pytest.mark.parametrize(
    "code", ["POST", "DOT", "BANK CHARGES", "C2", "M", "D", "S", "PADS", "AMAZONFEE"]
)
def test_named_non_product_codes_are_not_products(code):
    assert classify_stock_code(code) != "product"


def test_discount_and_sample_are_their_own_types():
    assert classify_stock_code("D") == "discount"
    assert classify_stock_code("S") == "sample"


def test_gift_vouchers_are_recognised_by_prefix():
    assert classify_stock_code("gift_0001_20") == "gift_voucher"


def test_unknown_codes_are_kept_and_labelled_unclassified():
    # Not dropped: the row is real, it just cannot be called merchandise until a
    # human promotes the code. The check suite reports how much money that is.
    assert classify_stock_code("ZZZZZ") == "unclassified"
    assert classify_stock_code("ADJUST") == "manual_adjustment"
