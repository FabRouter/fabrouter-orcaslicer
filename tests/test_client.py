import json
import urllib.error

import pytest

from fabrouter_client import client as fx


class _FakeHeaders:
    def __init__(self, content_type: str):
        self._content_type = content_type

    def get(self, name, default=None):
        if name == "Content-Type":
            return self._content_type
        return default


class _FakeResponse:
    def __init__(self, body: bytes, content_type: str):
        self._body = body
        self.headers = _FakeHeaders(content_type)

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _tool_envelope(result_obj, is_error=False):
    return {
        "jsonrpc": "2.0",
        "id": "test",
        "result": {
            "content": [{"type": "text", "text": json.dumps(result_obj)}],
            "isError": is_error,
        },
    }


def _install_fake_urlopen(
    monkeypatch, body: bytes, content_type: str = "application/json"
):
    captured = {}

    def fake_urlopen(request, timeout=None):
        captured["request"] = request
        captured["timeout"] = timeout
        return _FakeResponse(body, content_type)

    monkeypatch.setattr(fx.urllib.request, "urlopen", fake_urlopen)
    return captured


def test_call_tool_sends_expected_request_shape(monkeypatch):
    envelope = _tool_envelope({"ok": True})
    captured = _install_fake_urlopen(monkeypatch, json.dumps(envelope).encode("utf-8"))

    result = fx.call_tool("check_part", {"process": "fdm"})

    assert result == {"ok": True}
    request = captured["request"]
    assert request.full_url == fx.DEFAULT_URL
    assert request.get_method() == "POST"
    assert request.get_header("Content-type") == "application/json"
    assert request.get_header("Accept") == "application/json, text/event-stream"
    assert request.get_header("Mcp-protocol-version") == fx.PROTOCOL_VERSION
    assert request.get_header("Mcp-method") == "tools/call"
    assert request.get_header("Mcp-name") == "check_part"
    assert request.get_header("User-agent") == fx.USER_AGENT

    payload = json.loads(request.data.decode("utf-8"))
    assert payload["jsonrpc"] == "2.0"
    assert payload["method"] == "tools/call"
    assert payload["params"]["name"] == "check_part"
    assert payload["params"]["arguments"] == {"process": "fdm"}
    meta = payload["params"]["_meta"]
    assert meta["io.modelcontextprotocol/protocolVersion"] == fx.PROTOCOL_VERSION
    assert meta["io.modelcontextprotocol/clientCapabilities"] == {}


def test_call_tool_parses_sse_response(monkeypatch):
    envelope = _tool_envelope({"ok": True, "issues": []})
    sse_body = f"event: message\ndata: {json.dumps(envelope)}\n\n".encode("utf-8")
    _install_fake_urlopen(monkeypatch, sse_body, content_type="text/event-stream")

    result = fx.call_tool("check_part", {"process": "fdm"})

    assert result == {"ok": True, "issues": []}


def test_call_tool_raises_on_http_error(monkeypatch):
    def fake_urlopen(request, timeout=None):
        raise urllib.error.HTTPError(
            fx.DEFAULT_URL, 500, "Internal Server Error", hdrs=None, fp=None
        )

    monkeypatch.setattr(fx.urllib.request, "urlopen", fake_urlopen)
    # HTTPError.read() needs a body; patch it after construction via a subclass is
    # fiddly, so build one with a real BytesIO-backed fp instead.
    import io

    def fake_urlopen_with_body(request, timeout=None):
        err = urllib.error.HTTPError(
            fx.DEFAULT_URL,
            500,
            "Internal Server Error",
            hdrs=None,
            fp=io.BytesIO(b"boom"),
        )
        raise err

    monkeypatch.setattr(fx.urllib.request, "urlopen", fake_urlopen_with_body)

    with pytest.raises(fx.FabRouterHTTPError) as excinfo:
        fx.call_tool("check_part", {"process": "fdm"})
    assert excinfo.value.status == 500
    assert "boom" in excinfo.value.body


def test_call_tool_raises_on_network_error(monkeypatch):
    def fake_urlopen(request, timeout=None):
        raise urllib.error.URLError("no route to host")

    monkeypatch.setattr(fx.urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(fx.FabRouterError, match="could not reach FabRouter"):
        fx.call_tool("check_part", {"process": "fdm"})


def test_call_tool_raises_fabrouter_tool_error_payload(monkeypatch):
    envelope = _tool_envelope(
        {"error": "unknown process 'foo'", "fix": "use fdm or sls_mjf"}
    )
    _install_fake_urlopen(monkeypatch, json.dumps(envelope).encode("utf-8"))

    with pytest.raises(fx.FabRouterToolError) as excinfo:
        fx.call_tool("check_part", {"process": "foo"})
    assert "unknown process" in str(excinfo.value)
    assert "use fdm or sls_mjf" in str(excinfo.value)


def test_call_tool_raises_fabrouter_tool_error_is_error_flag(monkeypatch):
    envelope = _tool_envelope("boom", is_error=True)
    _install_fake_urlopen(monkeypatch, json.dumps(envelope).encode("utf-8"))

    with pytest.raises(fx.FabRouterToolError):
        fx.call_tool("check_part", {"process": "fdm"})


def test_call_tool_raises_on_jsonrpc_error(monkeypatch):
    envelope = {
        "jsonrpc": "2.0",
        "id": "test",
        "error": {"code": -32601, "message": "Method not found"},
    }
    _install_fake_urlopen(monkeypatch, json.dumps(envelope).encode("utf-8"))

    with pytest.raises(fx.FabRouterError, match="Method not found"):
        fx.call_tool("nope", {})


def test_call_tool_raises_on_malformed_response(monkeypatch):
    envelope = {"jsonrpc": "2.0", "id": "test", "result": {}}
    _install_fake_urlopen(monkeypatch, json.dumps(envelope).encode("utf-8"))

    with pytest.raises(fx.FabRouterError, match="no text content"):
        fx.call_tool("check_part", {"process": "fdm"})


def test_check_part_builds_expected_arguments(monkeypatch):
    envelope = _tool_envelope({"ok": True, "issues": [], "facts": {}})
    captured = _install_fake_urlopen(monkeypatch, json.dumps(envelope).encode("utf-8"))

    result = fx.check_part(process="fdm", step_base64="QUJD", tolerance_mm=0.2)

    assert result["ok"] is True
    payload = json.loads(captured["request"].data.decode("utf-8"))
    args = payload["params"]["arguments"]
    assert args["process"] == "fdm"
    assert args["step_base64"] == "QUJD"
    assert args["tolerance_mm"] == 0.2
    assert args["expects_hollow"] is False
    assert "step_path" not in args
    assert "step_url" not in args


def test_estimate_cost_builds_expected_arguments(monkeypatch):
    envelope = _tool_envelope(
        {"currency": "USD", "unit_price": [5, 8], "total": [5, 8]}
    )
    captured = _install_fake_urlopen(monkeypatch, json.dumps(envelope).encode("utf-8"))

    result = fx.estimate_cost(
        process="fdm", step_base64="QUJD", quantity=3, country="in"
    )

    assert result["currency"] == "USD"
    payload = json.loads(captured["request"].data.decode("utf-8"))
    assert payload["params"]["name"] == "estimate_cost"
    args = payload["params"]["arguments"]
    assert args["process"] == "fdm"
    assert args["quantity"] == 3
    assert args["country"] == "in"  # caller's responsibility to normalise case


def test_find_makers_builds_expected_arguments(monkeypatch):
    envelope = _tool_envelope({"makers": [], "country": "IN", "process": "sls_mjf"})
    captured = _install_fake_urlopen(monkeypatch, json.dumps(envelope).encode("utf-8"))

    result = fx.find_makers(
        process="sls_mjf", country="IN", quantity=5, city="Hyderabad"
    )

    assert result["process"] == "sls_mjf"
    payload = json.loads(captured["request"].data.decode("utf-8"))
    assert payload["params"]["name"] == "find_makers"
    args = payload["params"]["arguments"]
    assert args["process"] == "sls_mjf"
    assert args["country"] == "IN"
    assert args["quantity"] == 5
    assert args["city"] == "Hyderabad"


def test_to_base64_roundtrip():
    data = b"\x00\x01binary-stl-bytes\xff"
    encoded = fx.to_base64(data)
    import base64

    assert base64.b64decode(encoded) == data
