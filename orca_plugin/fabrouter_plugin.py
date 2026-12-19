# /// script
# requires-python = ">=3.9"
# dependencies = []
#
# [tool.orcaslicer.plugin]
# name = "FabRouter Manufacturability Check"
# description = "Checks the current plate's models for 3D-printing manufacturability (FDM or SLS/MJF) and shows a rough FabRouter price. Prices are estimates, not quotes."
# author = "Virat Kota"
# version = "0.1.0"
# ///
"""OrcaSlicer "script" plugin: FabRouter manufacturability check + rough price.

THIN ADAPTER -- READ THIS FIRST
================================
This file is the UI glue between OrcaSlicer's documented plugin API and the
tested, dependency-free ``fabrouter_client`` package (see
``fabrouter_client/client.py`` and ``fabrouter_client/stl_export.py``).
Everything that touches the network or builds STL bytes is already covered
by ``tests/`` and runs with plain ``pytest`` outside OrcaSlicer. This file
itself has NOT been run inside a real OrcaSlicer install (none was
available to test against) -- see the README's "What is verified /
unverified" section for the exact list of calls below that are grounded in
the published docs (orcaslicer.com/wiki/developer_reference/plugin_development)
versus inferred.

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

Known limitation (unverified): the documented host API
(``orca.host.model().objects()``) has no plate-level accessor, so this
exports every object/instance currently in the model, not only those on
the active plate -- OrcaSlicer's plugin docs do not describe a way to tell
them apart. See the README.
"""

from __future__ import annotations

import html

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
  .note { color: #666; font-size: 12px; margin-top: 12px; }
  button { margin-top: 16px; padding: 8px 14px; font-weight: 600; }
</style></head>
<body>
  <h3>FabRouter: check &amp; price (3D printing)</h3>
  <label for="process">Process</label>
  <select id="process">
    <option value="fdm" selected>FDM (plastic filament, cheapest)</option>
    <option value="sls_mjf">SLS / MJF (nylon powder, stronger, no supports)</option>
  </select>
  <div class="row">
    <div>
      <label for="quantity">Quantity</label>
      <input id="quantity" type="number" min="1" step="1" value="1">
    </div>
    <div>
      <label for="country">Buyer country (ISO code)</label>
      <input id="country" type="text" maxlength="2" value="US">
    </div>
  </div>
  <p class="note">
    The current plate's model will be sent to the FabRouter server as an STL
    file (no personal data) only after you click the button below.
  </p>
  <button id="go">Check &amp; price</button>
  <script>
    document.getElementById('go').addEventListener('click', function () {
      orca.submit({
        process: document.getElementById('process').value,
        quantity: document.getElementById('quantity').value,
        country: document.getElementById('country').value
      });
    });
  </script>
</body>
</html>
"""


def _collect_options():
    """Modal options dialog. Returns the submitted dict, or None if the
    user closed it without clicking the button (per the documented
    ``orca.host.ui.show_dialog``: it returns ``orca.submit()``'s payload,
    or ``None`` if dismissed). Nothing is sent to FabRouter before this
    returns a non-None value.
    """
    return orca.host.ui.show_dialog(
        html=OPTIONS_PAGE, title="FabRouter", width=480, height=440
    )


def _mesh_world_triangles(volume, instance):
    """Local->world triangles for one ModelVolume, using the documented
    ``TriangleMesh.vertices()``/``triangles()`` plus the combined
    volume*instance transform (the worked example in the Host API docs
    computes world space as ``instance.matrix() @ volume.matrix()``).
    """
    mesh = volume.mesh()
    vertices = mesh.vertices()
    indices = mesh.triangles()
    # The docs' own worked example multiplies instance.matrix() @ volume.matrix();
    # Python's `@` needs numpy arrays, which is what the host API already returns here.
    combined = instance.matrix() @ volume.matrix()
    return stl_export.mesh_to_world_triangles(vertices, indices, combined)


def _export_model_stl_bytes() -> bytes:
    """Every object currently in the model (see the module docstring's
    "known limitation": there is no documented way to filter to just the
    active plate), flattened to one binary STL in world-space mm.
    """
    model = orca.host.model()
    triangles: list = []
    for obj in model.objects():
        instances = obj.instances()
        if not instances:
            continue
        for instance in instances:
            for volume in obj.volumes():
                triangles.extend(_mesh_world_triangles(volume, instance))
    if not triangles:
        raise RuntimeError("no printable geometry found on the plate")
    return stl_export.write_binary_stl(triangles)


def _issue_rows_html(issues: list) -> str:
    if not issues:
        return "<tr><td colspan='3'><em>no issues</em></td></tr>"
    rows = []
    for issue in issues:
        severity = html.escape(str(issue.get("severity", "")))
        message = html.escape(str(issue.get("message", "")))
        fix = html.escape(str(issue.get("fix", "")))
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
    lead_str = html.escape(str(lead)) if lead else "unknown"
    return (
        f"<p><b>Unit price:</b> {unit_str} {currency} &nbsp; "
        f"<b>Order total:</b> {total_str} {currency} &nbsp; "
        f"<b>Lead time (business days):</b> {lead_str}</p>"
    )


def _makers_html(makers: dict | None) -> str:
    if not makers or not makers.get("makers"):
        return ""
    rows = []
    for maker in makers["makers"][:5]:
        name = html.escape(str(maker.get("name", "")))
        kind = html.escape(str(maker.get("kind", "")))
        url = html.escape(str(maker.get("url", "")))
        rows.append(f"<li><b>{name}</b> ({kind}) -- <a href='{url}'>{url}</a></li>")
    return "<h4>SLS/MJF makers</h4><ul>" + "\n".join(rows) + "</ul>"


def _render_results_html(
    process: str,
    check: dict,
    cost: dict | None,
    alt_process: str | None,
    alt_check: dict | None,
    alt_cost: dict | None,
    makers: dict | None,
) -> str:
    status = "PASS" if check.get("ok") else "FAIL"
    warn_or_info = any(
        i.get("severity") in ("warning", "info") for i in check.get("issues", [])
    )
    if status == "PASS" and warn_or_info:
        status = "WARN"
    alt_section = ""
    if alt_process:
        alt_status = "PASS" if (alt_check or {}).get("ok") else "FAIL"
        alt_section = (
            f"<hr><h3>Suggested alternative: {html.escape(alt_process)} ({alt_status})</h3>"
            f"<table border='1' cellpadding='4' cellspacing='0'><tr><th>Severity</th><th>Message</th><th>Fix</th></tr>"
            f"{_issue_rows_html((alt_check or {}).get('issues', []))}</table>"
            f"{_price_html(alt_cost)}{_makers_html(makers)}"
        )
    return f"""
<!doctype html>
<html>
<head><meta charset="utf-8"><style>
  body {{ font-family: -apple-system, Segoe UI, sans-serif; padding: 16px; font-size: 13px; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 8px; }}
  th, td {{ text-align: left; padding: 4px 8px; }}
  .note {{ color: #666; font-size: 12px; margin-top: 16px; }}
</style></head>
<body>
  <h3>FabRouter: {html.escape(process)} -- {status}</h3>
  <table border="1" cellpadding="4" cellspacing="0">
    <tr><th>Severity</th><th>Message</th><th>Fix</th></tr>
    {_issue_rows_html(check.get("issues", []))}
  </table>
  {_price_html(cost)}
  {alt_section}
  <p class="note">
    Prices are rough FabRouter cost-model estimates, not quotes from a maker --
    real prices commonly differ by &plusmn;50%. The model was sent to the
    hosted FabRouter server (vbottechnologies.com); result files there expire
    after about 24 hours. See the plugin's README for details.
  </p>
</body>
</html>
"""


class FabRouterCheckAndPrice(orca.script.ScriptPluginCapabilityBase):
    """Script capability: "Plugins dialog -> Run" triggers execute()."""

    def get_name(self):
        return "FabRouter: Check & Price (3D Printing)"

    def execute(self):
        options = _collect_options()
        if not options:
            return orca.ExecutionResult.skipped("cancelled by user")

        process = str(options.get("process") or "fdm")
        if process not in ("fdm", "sls_mjf"):
            process = "fdm"
        try:
            quantity = max(1, int(float(options.get("quantity") or 1)))
        except (TypeError, ValueError):
            quantity = 1
        country = str(options.get("country") or "US").strip().upper()[:2] or "US"

        try:
            stl_bytes = _export_model_stl_bytes()
        except (
            Exception
        ) as exc:  # the model graph can fail in ways the docs don't enumerate
            orca.host.ui.message(
                f"Could not read the current model: {exc}",
                title="FabRouter",
                buttons="ok",
                icon="error",
            )
            return orca.ExecutionResult.skipped(f"model export failed: {exc}")

        if len(stl_bytes) > fx.MAX_STEP_BYTES:
            orca.host.ui.message(
                f"The exported mesh is {len(stl_bytes) / 1e6:.2f} MB, over FabRouter's 3 MB limit. "
                "Simplify or split the model and try again.",
                title="FabRouter",
                buttons="ok",
                icon="warning",
            )
            return orca.ExecutionResult.skipped("model over FabRouter's 3 MB limit")

        step_b64 = fx.to_base64(stl_bytes)

        try:
            check = fx.check_part(
                process=process, step_base64=step_b64, base_url=FABROUTER_URL
            )
            cost = fx.estimate_cost(
                process=process,
                step_base64=step_b64,
                quantity=quantity,
                country=country,
                base_url=FABROUTER_URL,
            )
        except fx.FabRouterError as exc:
            orca.host.ui.message(
                f"FabRouter request failed: {exc}",
                title="FabRouter",
                buttons="ok",
                icon="error",
            )
            return orca.ExecutionResult.skipped(f"FabRouter request failed: {exc}")

        alt_process = None
        alt_check = None
        alt_cost = None
        makers = None
        issues = check.get("issues", [])
        oversize = any(i.get("code") == "TOO_BIG" for i in issues)
        if process == "fdm" and (not check.get("ok") or oversize):
            alt_process = "sls_mjf"
            try:
                alt_check = fx.check_part(
                    process=alt_process, step_base64=step_b64, base_url=FABROUTER_URL
                )
                alt_cost = fx.estimate_cost(
                    process=alt_process,
                    step_base64=step_b64,
                    quantity=quantity,
                    country=country,
                    base_url=FABROUTER_URL,
                )
                makers = fx.find_makers(
                    process=alt_process,
                    country=country,
                    quantity=quantity,
                    base_url=FABROUTER_URL,
                )
            except fx.FabRouterError:
                pass  # the main FDM result still shows even if the sls_mjf suggestion fails

        html_out = _render_results_html(
            process, check, cost, alt_process, alt_check, alt_cost, makers
        )
        orca.host.ui.show_dialog(
            html=html_out, title="FabRouter results", width=680, height=600
        )
        return orca.ExecutionResult.success("FabRouter check complete")


@orca.plugin
class FabRouterPlugin(orca.base):
    def register_capabilities(self):
        orca.request_permissions(network_http=[FABROUTER_URL])
        orca.register_capability(FabRouterCheckAndPrice)
