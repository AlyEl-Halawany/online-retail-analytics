"""The quality suite, run against the real load.

`render` is what a human reads; a FAIL line anywhere means the pipeline's
published numbers moved. `scripts/check.py` is the gate in CI; this test is the
same assertion in pytest form so a red suite is not only visible in a log.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.integration


def test_every_check_passes_on_the_real_load(loaded_paths):
    from cip.quality.checks import render, run_checks

    results = run_checks(loaded_paths)
    text = render(results)
    assert "FAIL" not in text, text
    assert len(results) >= 16
