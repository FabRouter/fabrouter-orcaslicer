# /// script
# requires-python = ">=3.9"
# dependencies = ["numpy"]
#
# [tool.orcaslicer.plugin]
# name = "FabRouter Manufacturability Check"
# description = "Checks the printable models in your project for 3D-printing manufacturability (FDM or SLS/MJF) and shows a rough FabRouter price. Prices are estimates, not quotes."
# author = "FabRouter"
# version = "0.1.0"
# ///
"""OrcaSlicer "script" plugin: FabRouter manufacturability check + rough price.

THIN ADAPTER -- READ THIS FIRST
================================
This file is the UI glue between OrcaSlicer's documented plugin API and the
tested, dependency-free ``fabrouter_client`` package (see
``fabrouter_client/client.py`` and ``fabrouter_client/stl_export.py``).
Everything that touches the network or builds STL bytes is already covered
by ``tests/`` and runs with plain ``pytest`` outside OrcaSlicer. The orca API
calls below were checked against the API that OrcaSlicer 2.5.4 itself
reports (``dir()`` and docstrings of the ``orca`` module, read inside the
app), and ``tests/test_plugin_flow.py`` runs this file against a fake
``orca`` module.

What it does
------------
1. Opens a small HTML dialog so the user picks the process (fdm / sls_mjf),
   quantity and country, and clicks "Check & price" -- nothing is sent
   anywhere before that click.
2. Reads every object currently in the model via the documented
   ``orca.host`` API, builds a binary STL in world coordinates (pure
   Python -- OrcaSlicer's docs do not expose a ready-made STL/3MF
   exporter), and refuses with a clear message if the result is over
   FabRouter's 3 MB limit.
3. Calls FabRouter's ``check_part`` then ``estimate_cost`` for the chosen
   process. If FDM fails or the part is oversize, it also checks sls_mjf
   and offers ``find_makers`` results for it.
4. Shows pass/warn/fail issues (with their ``fix`` text), the rough price
   range, and a "these are estimates, not quotes" note in a result dialog.

Known limitation: the host API exposes ``Model.current_plate_index`` but no
way to tell which plate an object sits on, so this exports every printable
instance in the model, not only those on the active plate. See the README.
"""

from __future__ import annotations

import html
import json

import orca  # provided by the OrcaSlicer host; not installable via pip

# BUILD:STRIP-START -- scripts/build_plugin.py removes this block and defines
# `fx` and `stl_export` as plain namespaces over the inlined client/stl_export
# source instead, so the bundled single-file plugin needs no sibling package.
import os
import sys

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from fabrouter_client import client as fx  # noqa: E402  (sys.path set up just above)
from fabrouter_client import stl_export  # noqa: E402
# BUILD:STRIP-END

FABROUTER_URL = fx.DEFAULT_URL

OPTIONS_PAGE = """
<!doctype html>
<html>
<head><meta charset="utf-8"><style>
  body { font-family: -apple-system, Segoe UI, sans-serif; padding: 16px; }
  label { display: block; margin-top: 10px; font-weight: 600; }
  select, input { width: 100%; padding: 6px; margin-top: 4px; box-sizing: border-box; }
  .row { display: flex; gap: 12px; }
  .row > div { flex: 1; }
  .note { opacity: 0.7; font-size: 12px; margin-top: 12px; }
  button { margin-top: 16px; padding: 8px 14px; font-weight: 600; }
  table { width: 100%; border-collapse: collapse; margin-top: 8px; font-size: 13px; }
  th, td { text-align: left; padding: 4px 8px; border: 1px solid rgba(128, 128, 128, 0.5); vertical-align: top; }
  .error { color: #e5484d; font-weight: 600; }
  .ok { color: #30a46c; font-weight: 600; }
  .warn { color: #f5a524; font-weight: 600; }
  a { color: #4ea1ff; }
</style></head>
<body>
<div id="options">
  <h3>FabRouter: can I print this?</h3>
  <label for="mode">Where will it be printed?</label>
  <select id="mode">
    <option value="home" selected>On my own printer</option>
    <option value="shop">By a print shop (price and makers)</option>
  </select>
  <div id="home-fields">
    <div class="row">
      <div><label for="bed_x">Bed X (mm)</label><input id="bed_x" type="number" min="1" step="any" value="@BED_X@"></div>
      <div><label for="bed_y">Bed Y (mm)</label><input id="bed_y" type="number" min="1" step="any" value="@BED_Y@"></div>
      <div><label for="bed_z">Max height (mm)</label><input id="bed_z" type="number" min="1" step="any" value="@BED_Z@"></div>
      <div><label for="nozzle">Nozzle (mm)</label><input id="nozzle" type="number" min="0.1" step="any" value="@NOZZLE@"></div>
    </div>
    <p class="note">@PRINTER_NOTE@</p>
  </div>
  <div id="shop-fields" hidden>
    <div class="row">
      <div>
        <label for="process">Process</label>
        <select id="process">
          <option value="fdm" selected>FDM (plastic filament, cheapest)</option>
          <option value="sls_mjf">SLS / MJF (nylon powder, stronger, no supports)</option>
        </select>
      </div>
      <div><label for="quantity">Quantity</label><input id="quantity" type="number" min="1" step="1" value="1"></div>
    </div>
  </div>
  <label for="country">Your country (ISO code, for print-shop prices)</label>
  <input id="country" type="text" maxlength="2" value="US">
  <p class="note">
    All printable models in this project will be sent to the FabRouter server as an STL
    file (no personal data) only after you click Check.
  </p>
  <button id="go">Check</button>
  <p id="busy" class="note" hidden>Checking with FabRouter, this takes a few seconds&hellip;</p>
</div>
<div id="results"></div>
  <script>
    // The plugin posts the results (or an error) back as an HTML fragment.
    window.orca.onMessage(function (data) {
      var fragment = typeof data === 'string' ? data : (data && data.html) || '';
      document.getElementById('options').hidden = true;
      document.getElementById('results').innerHTML = fragment +
        '<button onclick="window.orca.close()">Close</button>';
    });
    document.getElementById('mode').addEventListener('change', function () {
      var home = this.value === 'home';
      document.getElementById('home-fields').hidden = !home;
      document.getElementById('shop-fields').hidden = home;
    });
    document.getElementById('go').addEventListener('click', function () {
      this.disabled = true;
      document.getElementById('busy').hidden = false;
      function v(id) { return document.getElementById(id).value; }
      window.orca.postMessage({
        mode: v('mode'),
        bed_x: v('bed_x'), bed_y: v('bed_y'), bed_z: v('bed_z'), nozzle: v('nozzle'),
        process: document.getElementById('process').value,
        quantity: document.getElementById('quantity').value,
        country: document.getElementById('country').value
      });
    });
  </script>
</body>
</html>
"""


# UiWindow handles must stay referenced while their windows are open.
_open_windows: list = []


def _show_window(page: str, title: str, width: int, height: int, on_message=None):
    """Open a modeless HTML window with ``orca.host.ui.create_window``. The
    page's ``window.orca.postMessage(obj)`` calls ``on_message(obj)`` on the UI
    thread, and ``window.post(x)`` reaches the page's ``window.orca.onMessage``.
    (``window.orca.submit`` is not used: it closes the window.)
    """
    ui = orca.host.ui
    window = ui.create_window(
        page,
        title=title,
        width=width,
        height=height,
        on_message=on_message,
        on_close=lambda *_: _forget(window_ref),
        style=ui.WINDOW_MODELESS,
    )
    window_ref = window
    _open_windows.append(window)
    return window


def _forget(window) -> None:
    if window in _open_windows:
        _open_windows.remove(window)


def _as_options(data) -> dict | None:
    """The submit payload arrives as a dict, or as JSON text on some hosts."""
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return None
    return data if isinstance(data, dict) else None


DEFAULT_PRINTER = {"bed_x": 256.0, "bed_y": 256.0, "bed_z": 256.0, "nozzle": 0.4}


def _floats(value) -> list[float]:
    """Numbers from a config value: 250, "0.4", "0.4,0.4", ["0.4", "0.6"] or "0x0,256x0"."""
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else str(value).replace(";", ",").split(",")
    out: list[float] = []
    for item in items:
        for part in str(item).lower().split("x"):
            try:
                out.append(float(part))
            except ValueError:
                pass
    return out


def _bed_size(printable_area) -> tuple[float, float] | None:
    """Width and depth of a bed given as points, e.g. "0x0,256x0,256x256,0x256"."""
    points = printable_area if isinstance(printable_area, (list, tuple)) else str(printable_area or "").split(",")
    xs, ys = [], []
    for point in points:
        nums = _floats(point) if not isinstance(point, (list, tuple)) else [float(c) for c in point]
        if len(nums) == 2:
            xs.append(nums[0])
            ys.append(nums[1])
    if len(xs) < 3:
        return None
    width, depth = max(xs) - min(xs), max(ys) - min(ys)
    return (width, depth) if width > 0 and depth > 0 else None


def _read_config(key: str):
    """One setting of the merged configuration (selected printer, filament and process) as
    OrcaSlicer serializes it, e.g. "0x0,256x0,256x256,0x256"; None if it cannot be read."""
    try:
        return orca.host.preset_bundle().full_config_value(key)
    except Exception:  # presets still loading, or no printer selected
        return None


def _detect_printer() -> dict:
    """The selected printer's bed and nozzle, or defaults with ``detected`` False."""
    printer = dict(DEFAULT_PRINTER, detected=False)
    bed = _bed_size(_read_config("printable_area"))
    height = _floats(_read_config("printable_height"))
    nozzle = _floats(_read_config("nozzle_diameter"))
    if bed and height and nozzle:
        printer.update(bed_x=bed[0], bed_y=bed[1], bed_z=height[0], nozzle=nozzle[0], detected=True)
    return printer


def _num(value: float) -> str:
    return f"{value:g}"


def _options_page(printer: dict) -> str:
    note = (
        "Read from the printer selected in OrcaSlicer."
        if printer.get("detected")
        else "Could not read your printer's settings: check these match your printer."
    )
    page = OPTIONS_PAGE
    for key, value in (("@BED_X@", _num(printer["bed_x"])), ("@BED_Y@", _num(printer["bed_y"])),
                       ("@BED_Z@", _num(printer["bed_z"])), ("@NOZZLE@", _num(printer["nozzle"])),
                       ("@PRINTER_NOTE@", note)):
        page = page.replace(key, html.escape(value))
    return page


def _matmul4(a, b) -> list[list[float]]:
    rows_a = [[float(x) for x in row] for row in a]
    rows_b = [[float(x) for x in row] for row in b]
    return [[sum(rows_a[i][k] * rows_b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def _mesh_world_triangles(volume, instance):
    """Local->world triangles for one ModelVolume, using the documented
    ``TriangleMesh.vertices()``/``triangles()`` plus the combined
    volume*instance transform (the worked example in the Host API docs
    computes world space as ``instance.matrix() @ volume.matrix()``).
    """
    mesh = volume.mesh()
    vertices = mesh.vertices()
    indices = mesh.triangles()
    combined = _matmul4(instance.matrix(), volume.matrix())
    return stl_export.mesh_to_world_triangles(vertices, indices, combined)


def _export_model() -> tuple[bytes, list[list[float]]]:
    """Every printable instance in the model (see the module docstring's "known
    limitation": there is no way to filter to just the active plate), as one binary
    STL in world-space mm, plus each instance's bounding-box size.
    """
    model = orca.host.model()
    triangles: list = []
    sizes: list[list[float]] = []
    for obj in model.objects():
        for instance in obj.instances():
            if not _flag(instance, "is_printable", True):
                continue
            own: list = []
            for volume in obj.volumes():
                # Modifiers, support blockers and negative volumes are not printed geometry.
                if not _flag(volume, "is_model_part", True):
                    continue
                own.extend(_mesh_world_triangles(volume, instance))
            if own:
                points = [p for tri in own for p in tri]
                sizes.append([max(p[i] for p in points) - min(p[i] for p in points) for i in range(3)])
                triangles.extend(own)
    if not triangles:
        raise RuntimeError("no printable geometry found on the plate")
    return stl_export.write_binary_stl(triangles), sizes


def _export_model_stl_bytes() -> bytes:
    return _export_model()[0]


def _flag(obj, name: str, default: bool) -> bool:
    value = getattr(obj, name, default)
    return bool(value() if callable(value) else value)


PROCESS = {"fdm": "FDM (plastic filament)", "sls_mjf": "SLS / MJF (nylon powder)"}
SEVERITY = {"error": "Problem", "warning": "Warning", "info": "Note"}


KIND = {"online_instant_quote": "instant quote online", "online_quote": "quote online"}


def _plain(text: str) -> str:
    """The server names processes by code ("sls_mjf needs >= 1 mm"); people don't."""
    return text.replace("sls_mjf", "SLS / MJF").replace("fdm needs", "FDM needs")


def _issue_rows_html(issues: list) -> str:
    if not issues:
        return "<tr><td colspan='3'><em>no issues</em></td></tr>"
    rows = []
    for issue in issues:
        severity = SEVERITY.get(issue.get("severity"), html.escape(str(issue.get("severity", ""))))
        message = html.escape(_plain(str(issue.get("message", ""))))
        fix = html.escape(_plain(str(issue.get("fix", ""))))
        rows.append(f"<tr><td>{severity}</td><td>{message}</td><td>{fix}</td></tr>")
    return "\n".join(rows)


def _price_html(cost: dict | None) -> str:
    if not cost:
        return "<p><em>no price estimate available</em></p>"
    currency = html.escape(str(cost.get("currency", "")))
    unit = cost.get("unit_price")
    total = cost.get("total")
    lead = cost.get("lead_time_business_days")
    unit_str = (
        f"{unit[0]:.2f}-{unit[1]:.2f}"
        if isinstance(unit, list) and len(unit) == 2
        else html.escape(str(unit))
    )
    total_str = (
        f"{total[0]:.2f}-{total[1]:.2f}"
        if isinstance(total, list) and len(total) == 2
        else html.escape(str(total))
    )
    if isinstance(lead, list) and len(lead) == 2:
        lead_str = f"{lead[0]}-{lead[1]}"
    else:
        lead_str = html.escape(str(lead)) if lead else "unknown"
    if unit == total:  # one part
        return f"<p><b>Price for one:</b> {unit_str} {currency} &nbsp; <b>Lead time (business days):</b> {lead_str}</p>"
    return (
        f"<p><b>Unit price:</b> {unit_str} {currency} &nbsp; "
        f"<b>Order total:</b> {total_str} {currency} &nbsp; "
        f"<b>Lead time (business days):</b> {lead_str}</p>"
    )


def _makers_html(makers: dict | None, label: str) -> str:
    if not makers or not makers.get("makers"):
        return ""
    rows = []
    for maker in makers["makers"][:5]:
        name = html.escape(str(maker.get("name", "")))
        kind = str(maker.get("kind", ""))
        kind = html.escape(KIND.get(kind, kind.replace("_", " ")))
        url = html.escape(str(maker.get("url", "")))
        rows.append(f"<li><b>{name}</b> ({kind}) -- <a href='{url}'>{url}</a></li>")
    return f"<h4>{label} print services</h4><ul>" + "\n".join(rows) + "</ul>"


SENT_NOTE = """<p class="note">
    The model was sent to the hosted FabRouter server (vbottechnologies.com); result files
    there expire after about 24 hours. See the plugin's README for details.
  </p>"""
PRICE_NOTE = """<p class="note">
    Prices are rough FabRouter cost-model estimates, not quotes from a maker --
    real prices commonly differ by &plusmn;50%.
  </p>""" + SENT_NOTE


def _issues_table_html(issues: list) -> str:
    if not issues:
        return ""
    return f"<table><tr><th></th><th>What we found</th><th>Fix</th></tr>{_issue_rows_html(issues)}</table>"


def _process_html(process: str, check: dict, cost: dict | None, makers: dict | None) -> str:
    """One process: the verdict, what was found, and (only when it can be made) the price and who makes it."""
    name = html.escape(PROCESS.get(process, process))
    issues = check.get("issues", [])
    if not check.get("ok"):
        return f"<h3 class='error'>{name}: needs changes first</h3>{_issues_table_html(issues)}"
    warned = any(i.get("severity") == "warning" for i in issues)
    verdict = "can be made, with warnings" if warned else "can be made"
    return (f"<h3 class='{'warn' if warned else 'ok'}'>{name}: {verdict}</h3>{_issues_table_html(issues)}"
            f"{_price_html(cost)}{_makers_html(makers, name)}")


class FabRouterCheckAndPrice(orca.script.ScriptPluginCapabilityBase):
    """Script capability: "Plugins dialog -> Run" triggers execute()."""

    def get_name(self):
        return "FabRouter: Check & Price (3D Printing)"

    def execute(self):
        state: dict = {}

        def on_message(data) -> None:
            options = _as_options(data)
            if options is None:
                return
            # Results go back into this window: in OrcaSlicer 2.5.4 a second window
            # opened from a page callback stays blank.
            state["window"].post(_run_check(options))

        page = _options_page(_detect_printer())
        state["window"] = _show_window(page, "FabRouter", 680, 600, on_message=on_message)
        return orca.ExecutionResult.success("FabRouter options opened")


def _error(text: str) -> str:
    return f"<h3>FabRouter</h3><p class='error'>{html.escape(text)}</p>"


def _positive(value, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default


def _home_issues(check: dict, sizes: list[list[float]], printer: dict) -> list[dict]:
    """FabRouter's FDM check re-read for one home printer: size against its build volume
    (any orientation) and walls against its nozzle, instead of a print shop's limits."""
    nozzle = printer["nozzle"]
    issues: list[dict] = []
    for issue in check.get("issues", []):
        code = issue.get("code")
        if code == "TOO_BIG":
            continue  # replaced by the build-volume check below
        thickness = issue.get("value_mm")
        if code == "THIN_WALL" and isinstance(thickness, (int, float)):
            if thickness < nozzle:
                issues.append(dict(issue, severity="error",
                    message=f"Wall is {thickness:.2f} mm thick here, thinner than your {_num(nozzle)} mm nozzle: "
                    "the slicer will leave it out.",
                    fix=f"Thicken it to at least {_num(round(2 * nozzle, 2))} mm (two lines), or use a smaller nozzle."))
            elif thickness < 2 * nozzle:
                issues.append(dict(issue, severity="warning",
                    message=f"Wall is {thickness:.2f} mm thick here: only one line wide with your "
                    f"{_num(nozzle)} mm nozzle, so it will be weak.",
                    fix=f"Thicken it to {_num(round(2 * nozzle, 2))} mm or more for two lines."))
            continue  # thick enough for this nozzle
        issues.append(issue)
    volume = sorted((printer["bed_x"], printer["bed_y"], printer["bed_z"]), reverse=True)
    for size in sizes:
        dims = sorted(size, reverse=True)
        if any(d > v + 1e-6 for d, v in zip(dims, volume)):
            shown = " x ".join(f"{d:.0f}" for d in dims)
            issues.append(dict(code="TOO_BIG_FOR_PRINTER", severity="error",
                message=f"Part is {shown} mm; your printer's build volume is "
                f"{' x '.join(_num(v) for v in volume)} mm, so it does not fit lying flat or on its side.",
                fix="Try it diagonally on the bed, split it into pieces that fit, scale it down, "
                "or have it printed by a shop (below)."))
    return issues


def _home_verdict(issues: list[dict]) -> tuple[str, str]:
    severities = {i.get("severity") for i in issues}
    if "error" in severities:
        return "error", "Will not print well on your printer"
    if "warning" in severities:
        return "warn", "Prints on your printer, with warnings"
    return "ok", "Prints on your printer"


def _render_home_html(issues: list[dict], printer: dict, source: str) -> str:
    css, verdict = _home_verdict(issues)
    volume = " x ".join(_num(printer[k]) for k in ("bed_x", "bed_y", "bed_z"))
    table = _issues_table_html(issues)
    return (
        f"<h3 class='{css}'>{html.escape(verdict)}</h3>"
        f"<p class='note'>Checked against a {volume} mm build volume and a {_num(printer['nozzle'])} mm "
        f"nozzle ({html.escape(source)}).</p>{table}"
    )


def _run_check(options: dict) -> str:
    """Export the model and call FabRouter; return the results (or an error) as
    an HTML fragment. Runs only after the user clicked "Check".
    """
    country = str(options.get("country") or "US").strip().upper()[:2] or "US"
    try:
        stl_bytes, sizes = _export_model()
    except Exception as exc:  # the model graph can fail in ways the API does not enumerate
        return _error(f"Could not read the current model: {exc}")

    if len(stl_bytes) > fx.MAX_STEP_BYTES:
        return _error(
            f"The exported mesh is {len(stl_bytes) / 1e6:.2f} MB, over FabRouter's 3 MB limit. "
            "Simplify or split the model and try again."
        )
    step_b64 = fx.to_base64(stl_bytes)

    if options.get("mode") == "shop":
        process = str(options.get("process") or "fdm")
        if process not in ("fdm", "sls_mjf"):
            process = "fdm"
        try:
            quantity = max(1, int(float(options.get("quantity") or 1)))
        except (TypeError, ValueError):
            quantity = 1
        return _shop_results(step_b64, process, quantity, country)

    printer = {k: _positive(options.get(k), DEFAULT_PRINTER[k]) for k in DEFAULT_PRINTER}
    try:
        check = fx.check_part(process="fdm", step_base64=step_b64, base_url=FABROUTER_URL)
    except fx.FabRouterError as exc:
        return _error(f"FabRouter request failed: {exc}")
    issues = _home_issues(check, sizes, printer)
    home = _render_home_html(issues, printer, "your settings")
    if _home_verdict(issues)[0] != "error":
        return home + SENT_NOTE
    return home + "<hr>" + _shop_results(step_b64, "fdm", 1, country, home=True)


def _checked(step_b64: str, process: str, quantity: int, country: str) -> tuple[dict, dict | None, dict | None]:
    """The check for one process, with a price and makers only when the part passes it: a price for a part that
    can't be made as it is would mislead."""
    check = fx.check_part(process=process, step_base64=step_b64, base_url=FABROUTER_URL)
    if not check.get("ok"):
        return check, None, None
    cost = fx.estimate_cost(process=process, step_base64=step_b64, quantity=quantity, country=country,
                            base_url=FABROUTER_URL)
    try:
        makers = fx.find_makers(process=process, country=country, quantity=quantity, base_url=FABROUTER_URL)
    except fx.FabRouterError:
        makers = None  # the check and price still stand without the list of services
    return check, cost, makers


def _shop_results(step_b64: str, process: str, quantity: int, country: str, home: bool = False) -> str:
    """What a print shop could do with the part. ``home``: shown below a home-printer result that failed."""
    try:
        first = _checked(step_b64, process, quantity, country)
    except fx.FabRouterError as exc:
        return _error(f"FabRouter request failed: {exc}")
    sections = [(process, *first)]
    if process == "fdm" and not first[0].get("ok"):
        try:
            sections.append(("sls_mjf", *_checked(step_b64, "sls_mjf", quantity, country)))
        except fx.FabRouterError:
            pass  # the FDM result still shows even if the second process could not be checked
    possible = [x for x in sections if x[1].get("ok")]
    if home:
        if not possible:
            return ("<h3>A print shop can't make it as it is either</h3><p>"
                    + " and ".join(html.escape(PROCESS[x[0]]) for x in sections)
                    + (" both need" if len(sections) > 1 else " needs")
                    + " it changed too. Fix the problems above in your CAD tool, then check again.</p>" + SENT_NOTE)
        sections = possible
    title = "<h3>Get it made instead</h3>" if home else ""
    return title + "<hr>".join(_process_html(*x) for x in sections) + (PRICE_NOTE if possible else SENT_NOTE)


@orca.plugin
class FabRouterPlugin(orca.base):
    def register_capabilities(self):
        orca.request_permissions(network_http=[FABROUTER_URL])
        orca.register_capability(FabRouterCheckAndPrice)
