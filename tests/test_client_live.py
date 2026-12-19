"""Opt-in live test against the HOSTED FabRouter server.

Skipped unless FABROUTER_LIVE=1 is set, so the normal test run never makes
a network call. Sends only a tiny generated STL cube (no personal data) to
https://fabrouter.vbottechnologies.com/mcp and checks that check_part and
estimate_cost come back with the shapes the client module expects.

Run it explicitly with:
    FABROUTER_LIVE=1 python3 -m pytest tests/test_client_live.py -v
"""

import os

import pytest

from fabrouter_client import client as fx
from fabrouter_client import stl_export

pytestmark = pytest.mark.skipif(
    os.environ.get("FABROUTER_LIVE") != "1",
    reason="opt-in live test; set FABROUTER_LIVE=1 to run it",
)


@pytest.fixture(scope="module")
def cube_step_base64():
    data = stl_export.make_cube_stl_bytes(20.0)  # 20 mm cube, well under 3 MB
    assert len(data) < fx.MAX_STEP_BYTES
    return fx.to_base64(data)


def test_live_check_part_fdm(cube_step_base64):
    result = fx.check_part(process="fdm", step_base64=cube_step_base64)
    assert isinstance(result, dict)
    assert "ok" in result
    assert "issues" in result
    assert isinstance(result["issues"], list)


def test_live_estimate_cost_fdm(cube_step_base64):
    result = fx.estimate_cost(
        process="fdm", step_base64=cube_step_base64, quantity=1, country="US"
    )
    assert isinstance(result, dict)
    assert "currency" in result
    assert "unit_price" in result
    assert "total" in result
