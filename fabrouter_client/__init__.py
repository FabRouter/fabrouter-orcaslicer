"""Pure-stdlib client for the FabRouter MCP server.

No dependencies beyond the Python standard library (``urllib``, ``json``,
``base64``, ``struct``), so this package can be side-loaded into OrcaSlicer's
embedded Python interpreter as-is.
"""

from .client import (
    DEFAULT_URL,
    MAX_STEP_BYTES,
    PROTOCOL_VERSION,
    FabRouterError,
    FabRouterHTTPError,
    FabRouterToolError,
    call_tool,
    check_part,
    estimate_cost,
    find_makers,
    to_base64,
)

__all__ = [
    "DEFAULT_URL",
    "MAX_STEP_BYTES",
    "PROTOCOL_VERSION",
    "FabRouterError",
    "FabRouterHTTPError",
    "FabRouterToolError",
    "call_tool",
    "check_part",
    "estimate_cost",
    "find_makers",
    "to_base64",
]
