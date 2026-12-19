"""Minimal JSON-RPC/MCP client for the hosted FabRouter server.

Talks to a stateless streamable-HTTP MCP endpoint
(``https://fabrouter.vbottechnologies.com/mcp`` by default) using only the
Python standard library: ``urllib.request`` for the HTTP call, ``json`` for
the payload, and ``base64`` for encoding the mesh/STEP bytes. There is no
third-party dependency (no ``requests``, no official MCP SDK) so this module
can run unmodified inside OrcaSlicer's embedded Python interpreter.

Calling convention (verified working 2026-12 against protocol version
2026-07-28):

* ``POST`` the MCP endpoint with a JSON-RPC 2.0 envelope,
  ``method: "tools/call"``, ``params: {"name": <tool>, "arguments": {...},
  "_meta": {...}}``.
* Headers: ``Content-Type: application/json``,
  ``Accept: application/json, text/event-stream``,
  ``MCP-Protocol-Version: 2026-07-28``, ``Mcp-Method: tools/call``,
  ``Mcp-Name: <tool>``.
* Every ``params`` object must carry
  ``_meta.io.modelcontextprotocol/protocolVersion`` and
  ``_meta.io.modelcontextprotocol/clientCapabilities``.
* The response may be a plain JSON body or a ``text/event-stream`` (SSE)
  body; both are handled.
* The tool's actual result is JSON *text* inside the MCP tool-result
  envelope's ``content[].text`` field, which this module parses and
  returns as a plain ``dict``.

No personal data is ever sent: callers pass only the model geometry
(STEP/STL/3MF bytes), process, quantity, and a two-letter country code the
user picked.
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
import uuid
from typing import Any

PROTOCOL_VERSION = "2026-07-28"
DEFAULT_URL = "https://fabrouter.vbottechnologies.com/mcp"
USER_AGENT = "fabrouter-orcaslicer/0.1"
MAX_STEP_BYTES = (
    3 * 1024 * 1024
)  # FabRouter's own limit for step_base64 (STEP, STL or 3MF bytes).
DEFAULT_TIMEOUT = 60


class FabRouterError(Exception):
    """Base class for every error this module raises."""


class FabRouterHTTPError(FabRouterError):
    """The HTTP request itself failed (non-2xx status)."""

    def __init__(self, status: int, body: str):
        self.status = status
        self.body = body
        super().__init__(f"FabRouter HTTP {status}: {body[:500]}")


class FabRouterToolError(FabRouterError):
    """The MCP call succeeded, but the tool itself reported an error
    (``{"error": "...", "fix": "..."}``) or the result had ``isError: true``.
    """

    def __init__(self, detail: Any):
        self.detail = detail
        message = detail.get("error") if isinstance(detail, dict) else detail
        fix = detail.get("fix") if isinstance(detail, dict) else None
        text = str(message) if message is not None else str(detail)
        if fix:
            text = f"{text} (fix: {fix})"
        super().__init__(text)


def to_base64(data: bytes) -> str:
    """Base64-encode raw mesh/STEP bytes for the ``step_base64`` argument."""
    return base64.b64encode(data).decode("ascii")


def _client_meta() -> dict:
    return {
        "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
        "io.modelcontextprotocol/clientCapabilities": {},
    }


def _parse_sse(text: str) -> list[str]:
    """Split an ``text/event-stream`` body into its ``data:`` payloads.

    Per the SSE spec, a single event's data may span several ``data:``
    lines (joined with ``\\n``); events are separated by a blank line.
    Other fields (``event:``, ``id:``, ``retry:``, comments starting with
    ``:``) are ignored -- only the raw text of each JSON-RPC message
    is needed here.
    """
    messages: list[str] = []
    data_lines: list[str] = []
    for line in text.splitlines():
        if line.startswith("data:"):
            data_lines.append(line[len("data:") :].lstrip())
        elif line == "":
            if data_lines:
                messages.append("\n".join(data_lines))
                data_lines = []
        # any other SSE field is ignored
    if data_lines:
        messages.append("\n".join(data_lines))
    return messages


def _parse_envelope(raw: bytes, content_type: str) -> dict:
    text = raw.decode("utf-8", errors="replace")
    looks_like_sse = "text/event-stream" in (content_type or "")
    stripped = text.strip()
    if not looks_like_sse and (
        stripped.startswith("data:") or stripped.startswith("event:")
    ):
        # Be lenient: some proxies/servers don't set the content-type header
        # correctly even though the body is SSE-framed.
        looks_like_sse = True
    if looks_like_sse:
        messages = _parse_sse(text)
        if not messages:
            raise FabRouterError("empty SSE response from FabRouter")
        # A stateless streamable-HTTP call returns exactly one JSON-RPC
        # message; if a server ever sends more, the final one is the result.
        try:
            return json.loads(messages[-1])
        except json.JSONDecodeError as exc:
            raise FabRouterError(
                f"could not parse FabRouter SSE payload: {exc}"
            ) from exc
    try:
        return json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise FabRouterError(
            f"could not parse FabRouter response as JSON: {exc}"
        ) from exc


def _unwrap_tool_result(envelope: dict) -> Any:
    if not isinstance(envelope, dict):
        raise FabRouterError(f"unexpected FabRouter response shape: {envelope!r}")
    if "error" in envelope and envelope["error"] is not None:
        err = envelope["error"]
        code = err.get("code") if isinstance(err, dict) else None
        message = err.get("message") if isinstance(err, dict) else err
        raise FabRouterError(f"FabRouter JSON-RPC error {code}: {message}")
    result = envelope.get("result")
    if result is None:
        raise FabRouterError(f"malformed FabRouter response: no result ({envelope!r})")
    content = result.get("content") if isinstance(result, dict) else None
    text = None
    if content:
        parts = [
            c.get("text", "")
            for c in content
            if isinstance(c, dict) and c.get("type") == "text"
        ]
        if parts:
            text = "\n".join(parts)
    if text is None and isinstance(result, dict) and "structuredContent" in result:
        parsed = result["structuredContent"]
    elif text is not None:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise FabRouterError(f"tool result text was not JSON: {exc}") from exc
    else:
        raise FabRouterError(
            f"malformed FabRouter tool result: no text content ({result!r})"
        )
    if isinstance(result, dict) and result.get("isError"):
        raise FabRouterToolError(parsed)
    if isinstance(parsed, dict) and "error" in parsed:
        raise FabRouterToolError(parsed)
    return parsed


def call_tool(
    name: str,
    arguments: dict | None = None,
    *,
    base_url: str = DEFAULT_URL,
    timeout: float = DEFAULT_TIMEOUT,
) -> Any:
    """Call one FabRouter MCP tool and return its parsed JSON result.

    Raises :class:`FabRouterHTTPError` for a non-2xx HTTP response,
    :class:`FabRouterToolError` when the tool itself reports
    ``{"error": ...}``, and :class:`FabRouterError` for anything else
    that goes wrong (network failure, malformed response).
    """
    arguments = dict(arguments or {})
    payload = {
        "jsonrpc": "2.0",
        "id": str(uuid.uuid4()),
        "method": "tools/call",
        "params": {
            "name": name,
            "arguments": arguments,
            "_meta": _client_meta(),
        },
    }
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        base_url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
            "Mcp-Method": "tools/call",
            "Mcp-Name": name,
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            content_type = response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise FabRouterHTTPError(exc.code, body) from exc
    except urllib.error.URLError as exc:
        raise FabRouterError(
            f"could not reach FabRouter at {base_url}: {exc.reason}"
        ) from exc

    envelope = _parse_envelope(raw, content_type)
    return _unwrap_tool_result(envelope)


def check_part(
    *,
    process: str,
    step_base64: str | None = None,
    step_path: str | None = None,
    step_url: str | None = None,
    tolerance_mm: float | None = None,
    thickness_mm: float | None = None,
    expects_hollow: bool = False,
    callouts: list[dict] | None = None,
    base_url: str = DEFAULT_URL,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """``check_part``: advisory manufacturability check.

    One of ``step_base64``/``step_path``/``step_url`` is required.
    ``process`` is one of cnc_milling, cnc_turning, laser_cut_bend,
    sls_mjf, fdm, injection_moulding. An STL or 3MF mesh only works for
    "fdm" and "sls_mjf". Returns ``{"ok": bool, "issues": [...], "facts": {...}}``.
    """
    args: dict[str, Any] = {"process": process, "expects_hollow": expects_hollow}
    if step_base64 is not None:
        args["step_base64"] = step_base64
    if step_path is not None:
        args["step_path"] = step_path
    if step_url is not None:
        args["step_url"] = step_url
    if tolerance_mm is not None:
        args["tolerance_mm"] = tolerance_mm
    if thickness_mm is not None:
        args["thickness_mm"] = thickness_mm
    if callouts is not None:
        args["callouts"] = callouts
    return call_tool("check_part", args, base_url=base_url, timeout=timeout)


def estimate_cost(
    *,
    process: str = "auto",
    step_base64: str | None = None,
    step_path: str | None = None,
    step_url: str | None = None,
    material: str | None = None,
    quantity: int = 1,
    country: str = "US",
    tolerance_mm: float | None = None,
    thickness_mm: float | None = None,
    callouts: list[dict] | None = None,
    base_url: str = DEFAULT_URL,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """``estimate_cost``: a rough price, NOT a quote (real prices can differ +-50%).

    ``process="auto"`` prices the cheapest process the part passes.
    """
    args: dict[str, Any] = {
        "process": process,
        "quantity": quantity,
        "country": country,
    }
    if step_base64 is not None:
        args["step_base64"] = step_base64
    if step_path is not None:
        args["step_path"] = step_path
    if step_url is not None:
        args["step_url"] = step_url
    if material is not None:
        args["material"] = material
    if tolerance_mm is not None:
        args["tolerance_mm"] = tolerance_mm
    if thickness_mm is not None:
        args["thickness_mm"] = thickness_mm
    if callouts is not None:
        args["callouts"] = callouts
    return call_tool("estimate_cost", args, base_url=base_url, timeout=timeout)


def find_makers(
    *,
    process: str,
    country: str,
    quantity: int = 1,
    material: str | None = None,
    bbox_mm: list[float] | None = None,
    template: str | None = None,
    city: str | None = None,
    thickness_mm: float | None = None,
    needs_bending: bool = False,
    base_url: str = DEFAULT_URL,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """``find_makers``: services that make this process and reach the buyer's country."""
    args: dict[str, Any] = {
        "process": process,
        "country": country,
        "quantity": quantity,
        "needs_bending": needs_bending,
    }
    if material is not None:
        args["material"] = material
    if bbox_mm is not None:
        args["bbox_mm"] = bbox_mm
    if template is not None:
        args["template"] = template
    if city is not None:
        args["city"] = city
    if thickness_mm is not None:
        args["thickness_mm"] = thickness_mm
    return call_tool("find_makers", args, base_url=base_url, timeout=timeout)
