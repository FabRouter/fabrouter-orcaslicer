"""Runs orca_plugin/fabrouter_plugin.py against a fake ``orca`` module shaped
like the API OrcaSlicer 2.5.4 reports (create_window + on_message + post,
model().objects() -> volumes()/instances(), 4x4 matrices). FabRouter calls are
stubbed, so there is no network.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
IDENTITY = [[1.0, 0, 0, 0], [0, 1.0, 0, 0], [0, 0, 1.0, 0], [0, 0, 0, 1.0]]


class FakeWindow:
    def __init__(self, html: str, kwargs: dict) -> None:
        self.html = html
        self.kwargs = kwargs
        self.open = True
        self.posted: list = []

    def post(self, payload) -> None:
        self.posted.append(payload)

    def is_open(self) -> bool:
        return self.open

    def close(self) -> None:
        self.open = False
        if self.kwargs.get("on_close"):
            self.kwargs["on_close"]()

    def submit(self, data) -> None:
        self.kwargs["on_message"](data)


class Part:
    """A 10 mm cube volume, or a modifier when model_part is False."""

    def __init__(self, model_part: bool = True) -> None:
        self._model_part = model_part

    def is_model_part(self) -> bool:
        return self._model_part

    def matrix(self):
        return IDENTITY

    def mesh(self):
        verts = [(x, y, z) for x in (0, 10) for y in (0, 10) for z in (0, 10)]
        tris = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
                (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
        return types.SimpleNamespace(vertices=lambda: verts, triangles=lambda: tris)


class Instance:
    def __init__(self, printable: bool = True) -> None:
        self._printable = printable

    def is_printable(self) -> bool:
        return self._printable

    def matrix(self):
        return IDENTITY


def make_orca(objects: list) -> types.ModuleType:
    orca = types.ModuleType("orca")
    ui = types.SimpleNamespace(WINDOW_MODELESS=0, WINDOW_MODAL=1, windows=[])

    def create_window(html, **kwargs):
        window = FakeWindow(html, kwargs)
        ui.windows.append(window)
        return window

    ui.create_window = create_window
    orca.host = types.SimpleNamespace(ui=ui, model=lambda: types.SimpleNamespace(objects=lambda: objects))
    orca.script = types.SimpleNamespace(ScriptPluginCapabilityBase=object)
    orca.base = object
    orca.plugin = lambda cls: cls
    orca.request_permissions = lambda **kw: None
    orca.register_capability = lambda cls: None
    orca.ExecutionResult = types.SimpleNamespace(
        success=lambda message="", data="": ("success", message),
        skipped=lambda message="": ("skipped", message),
    )
    return orca


def load_plugin(monkeypatch, objects: list, bundled: bool = False):
    orca = make_orca(objects)
    monkeypatch.setitem(sys.modules, "orca", orca)
    if bundled:
        sys.path.insert(0, str(ROOT / "scripts"))
        import build_plugin

        plugin = types.ModuleType("fabrouter_bundle_under_test")
        exec(compile(build_plugin.build(), "fabrouter_orcaslicer_plugin_any.py", "exec"), plugin.__dict__)
    else:
        monkeypatch.syspath_prepend(str(ROOT))
        spec = importlib.util.spec_from_file_location("fabrouter_plugin_under_test", ROOT / "orca_plugin" / "fabrouter_plugin.py")
        plugin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(plugin)
    calls: list = []

    def check_part(process, step_base64, base_url):
        calls.append(("check_part", process, len(step_base64)))
        return {"ok": process != "fdm", "issues": [] if process != "fdm" else
                [{"code": "THIN_WALL", "severity": "error", "message": "fin <b>0.4 mm</b>", "fix": "thicken"}]}

    def estimate_cost(process, step_base64, quantity, country, base_url):
        calls.append(("estimate_cost", process, quantity, country))
        return {"currency": "USD", "unit_price": [15.0, 29.16], "total": [15.0, 29.16], "lead_time_business_days": 5}

    def find_makers(process, country, quantity, base_url):
        calls.append(("find_makers", process, country))
        return {"makers": [{"name": "Shop", "kind": "service", "url": "https://example.com"}]}

    monkeypatch.setattr(plugin.fx, "check_part", check_part)
    monkeypatch.setattr(plugin.fx, "estimate_cost", estimate_cost)
    monkeypatch.setattr(plugin.fx, "find_makers", find_makers)
    return plugin, orca.host.ui, calls


def test_nothing_is_sent_until_submit(monkeypatch):
    plugin, ui, calls = load_plugin(monkeypatch, [types.SimpleNamespace(instances=lambda: [Instance()], volumes=lambda: [Part()])])
    plugin.FabRouterCheckAndPrice().execute()
    assert len(ui.windows) == 1 and ui.windows[0].kwargs["style"] == ui.WINDOW_MODELESS
    assert "window.orca.postMessage(" in ui.windows[0].html
    assert "window.orca.submit(" not in ui.windows[0].html  # submit closes the window
    assert "window.orca.onMessage(" in ui.windows[0].html
    assert calls == []


@pytest.mark.parametrize("payload", [
    {"process": "fdm", "quantity": "3", "country": "in"},
    '{"process": "fdm", "quantity": "3", "country": "in"}',
])
def test_submit_checks_prices_and_shows_results(monkeypatch, payload):
    plugin, ui, calls = load_plugin(monkeypatch, [types.SimpleNamespace(instances=lambda: [Instance()], volumes=lambda: [Part()])])
    plugin.FabRouterCheckAndPrice().execute()
    options = ui.windows[0]
    options.submit(payload)
    assert ("estimate_cost", "fdm", 3, "IN") in calls
    assert ("find_makers", "sls_mjf", "IN") in calls  # FDM failed, so SLS/MJF is suggested
    assert len(ui.windows) == 1  # results go into the same window, not a new one
    (results,) = options.posted
    assert isinstance(results, str)
    assert "15.00-29.16 USD" in results
    assert "(business days):</b> 5" in results
    assert "fin &lt;b&gt;0.4 mm&lt;/b&gt;" in results  # issue text is escaped
    assert plugin._open_windows == [options]
    options.close()
    assert plugin._open_windows == []


def test_skips_modifiers_and_unprintable_instances(monkeypatch):
    objects = [
        types.SimpleNamespace(instances=lambda: [Instance()], volumes=lambda: [Part(), Part(model_part=False)]),
        types.SimpleNamespace(instances=lambda: [Instance(printable=False)], volumes=lambda: [Part()]),
    ]
    plugin, _, _ = load_plugin(monkeypatch, objects)
    stl = plugin._export_model_stl_bytes()
    assert int.from_bytes(stl[80:84], "little") == 12  # one cube only


def test_empty_model_shows_a_message(monkeypatch):
    plugin, ui, calls = load_plugin(monkeypatch, [])
    plugin.FabRouterCheckAndPrice().execute()
    ui.windows[0].submit({"process": "fdm"})
    assert calls == []
    assert "class='error'" in ui.windows[0].posted[0]
    assert "no printable geometry" in ui.windows[0].posted[0]


def test_bundled_single_file_runs_the_same_flow(monkeypatch):
    plugin, ui, calls = load_plugin(
        monkeypatch, [types.SimpleNamespace(instances=lambda: [Instance()], volumes=lambda: [Part()])], bundled=True
    )
    plugin.FabRouterCheckAndPrice().execute()
    ui.windows[0].submit({"process": "sls_mjf", "quantity": 2, "country": "DE"})
    assert ("estimate_cost", "sls_mjf", 2, "DE") in calls
    assert "15.00-29.16 USD" in ui.windows[0].posted[0]


def test_lead_time_range_is_formatted(monkeypatch):
    plugin, _, _ = load_plugin(monkeypatch, [])
    out = plugin._price_html({"currency": "USD", "unit_price": [1, 2], "total": [5, 10], "lead_time_business_days": [2, 6]})
    assert "(business days):</b> 2-6" in out
