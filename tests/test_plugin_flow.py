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


THIN_FIN = [{"code": "THIN_WALL", "severity": "error", "value_mm": 0.4, "message": "fin <b>0.4 mm</b>", "fix": "thicken"}]


def load_plugin(monkeypatch, objects: list, bundled: bool = False, fdm_issues: list | None = None, config: dict | None = None,
                sls_issues: list | None = None):
    orca = make_orca(objects)
    if config is not None:
        orca.host.preset_bundle = lambda: types.SimpleNamespace(full_config_value=lambda key: config.get(key))
    fdm_issues = THIN_FIN if fdm_issues is None else fdm_issues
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
        issues = fdm_issues if process == "fdm" else sls_issues or []
        return {"ok": not any(i["severity"] == "error" for i in issues), "issues": issues}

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
    {"mode": "shop", "process": "fdm", "quantity": "3", "country": "in"},
    '{"mode": "shop", "process": "fdm", "quantity": "3", "country": "in"}',
])
def test_submit_checks_prices_and_shows_results(monkeypatch, payload):
    plugin, ui, calls = load_plugin(monkeypatch, [types.SimpleNamespace(instances=lambda: [Instance()], volumes=lambda: [Part()])])
    plugin.FabRouterCheckAndPrice().execute()
    options = ui.windows[0]
    options.submit(payload)
    assert ("estimate_cost", "sls_mjf", 3, "IN") in calls
    assert not any(c[:2] == ("estimate_cost", "fdm") for c in calls)  # no price for a process it fails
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
    ui.windows[0].submit({"mode": "shop", "process": "sls_mjf", "quantity": 2, "country": "DE"})
    assert ("estimate_cost", "sls_mjf", 2, "DE") in calls
    assert "15.00-29.16 USD" in ui.windows[0].posted[0]


def test_lead_time_range_is_formatted(monkeypatch):
    plugin, _, _ = load_plugin(monkeypatch, [])
    out = plugin._price_html({"currency": "USD", "unit_price": [1, 2], "total": [5, 10], "lead_time_business_days": [2, 6]})
    assert "(business days):</b> 2-6" in out


def cube_model():
    return [types.SimpleNamespace(instances=lambda: [Instance()], volumes=lambda: [Part()])]


def test_home_mode_is_the_default_with_detected_printer(monkeypatch):
    config = {"printable_area": "0x0,180x0,180x180,0x180", "printable_height": "180", "nozzle_diameter": "0.4,0.4"}
    plugin, ui, _ = load_plugin(monkeypatch, cube_model(), config=config)
    plugin.FabRouterCheckAndPrice().execute()
    page = ui.windows[0].html
    assert '<option value="home" selected>' in page
    assert 'id="bed_x" type="number" min="1" step="any" value="180"' in page
    assert 'id="nozzle" type="number" min="0.1" step="any" value="0.4"' in page
    assert "Read from the printer selected in OrcaSlicer." in page


def test_home_mode_falls_back_to_editable_defaults(monkeypatch):
    plugin, ui, _ = load_plugin(monkeypatch, cube_model())
    plugin.FabRouterCheckAndPrice().execute()
    page = ui.windows[0].html
    assert 'id="bed_z" type="number" min="1" step="any" value="256"' in page
    assert "Could not read your printer" in page
    assert "@" not in page.split("<script>")[0]


def test_home_ok_needs_no_print_shop(monkeypatch):
    plugin, ui, calls = load_plugin(monkeypatch, cube_model(), fdm_issues=[])
    plugin.FabRouterCheckAndPrice().execute()
    ui.windows[0].submit({"mode": "home", "bed_x": 180, "bed_y": 180, "bed_z": 180, "nozzle": 0.4})
    out = ui.windows[0].posted[0]
    assert "Prints on your printer" in out and "Get it made instead" not in out
    assert [c[0] for c in calls] == ["check_part"]


def test_home_one_line_wall_is_a_warning_not_a_shop_referral(monkeypatch):
    plugin, ui, calls = load_plugin(monkeypatch, cube_model())  # 0.4 mm fin
    plugin.FabRouterCheckAndPrice().execute()
    ui.windows[0].submit({"mode": "home", "bed_x": 180, "bed_y": 180, "bed_z": 180, "nozzle": 0.4})
    out = ui.windows[0].posted[0]
    assert "Prints on your printer, with warnings" in out
    assert "only one line wide with your 0.4 mm nozzle" in out
    assert "Get it made instead" not in out and "estimate_cost" not in [c[0] for c in calls]


def test_home_wall_thinner_than_nozzle_refers_to_a_shop(monkeypatch):
    plugin, ui, calls = load_plugin(monkeypatch, cube_model())
    plugin.FabRouterCheckAndPrice().execute()
    ui.windows[0].submit({"mode": "home", "bed_x": 180, "bed_y": 180, "bed_z": 180, "nozzle": 0.6, "country": "in"})
    out = ui.windows[0].posted[0]
    assert "Will not print well on your printer" in out
    assert "thinner than your 0.6 mm nozzle" in out
    assert "Get it made instead" in out and "SLS / MJF (nylon powder): can be made" in out
    assert "FDM (plastic filament): needs changes" not in out  # already said above, for their own printer
    assert ("find_makers", "sls_mjf", "IN") in calls  # FDM fails on the fin, so the SLS fallback lists makers


def test_home_part_no_shop_can_make_gets_no_price_or_shops(monkeypatch):
    plugin, ui, calls = load_plugin(monkeypatch, cube_model(), sls_issues=THIN_FIN)
    plugin.FabRouterCheckAndPrice().execute()
    ui.windows[0].submit({"mode": "home", "bed_x": 180, "bed_y": 180, "bed_z": 180, "nozzle": 0.6})
    out = ui.windows[0].posted[0]
    assert "A print shop can't make it as it is either" in out
    assert "Get it made instead" not in out and "USD" not in out and "example.com" not in out
    assert {c[0] for c in calls} == {"check_part"}


def test_results_use_plain_words(monkeypatch):
    plugin, ui, _ = load_plugin(monkeypatch, cube_model())
    plugin.FabRouterCheckAndPrice().execute()
    ui.windows[0].submit({"mode": "shop", "process": "fdm", "quantity": 1, "country": "US"})
    out = ui.windows[0].posted[0]
    assert "FDM (plastic filament): needs changes first" in out and "<td>Problem</td>" in out
    assert not any(word in out for word in ("sls_mjf", "FAIL", "PASS", "Severity"))
    assert "(instant quote online)" in plugin._makers_html({"makers": [{"name": "A", "kind": "online_instant_quote"}]}, "FDM")
    assert "SLS / MJF needs" in plugin._issue_rows_html([{"severity": "error", "message": "sls_mjf needs 1 mm"}])


def test_home_part_bigger_than_the_bed(monkeypatch):
    too_big = [{"code": "TOO_BIG", "severity": "error", "message": "generic envelope", "fix": "split"}]
    plugin, ui, _ = load_plugin(monkeypatch, cube_model(), fdm_issues=too_big)  # the cube is 10 mm
    plugin.FabRouterCheckAndPrice().execute()
    ui.windows[0].submit({"mode": "home", "bed_x": 200, "bed_y": 200, "bed_z": 12, "nozzle": 0.4})
    out = ui.windows[0].posted[0]
    assert "generic envelope" not in out  # the shop envelope is replaced by the user's own printer
    assert "Prints on your printer" in out
    ui.windows[0].submit({"mode": "home", "bed_x": 8, "bed_y": 8, "bed_z": 200, "nozzle": 0.4})
    assert "does not fit lying flat or on its side" in ui.windows[0].posted[1]


@pytest.mark.parametrize("area, expected", [
    ("0x0,256x0,256x256,0x256", (256.0, 256.0)),
    (["-5x-5", "175x-5", "175x175", "-5x175"], (180.0, 180.0)),
    ("", None),
])
def test_bed_size_parsing(monkeypatch, area, expected):
    plugin, _, _ = load_plugin(monkeypatch, [])
    assert plugin._bed_size(area) == expected
