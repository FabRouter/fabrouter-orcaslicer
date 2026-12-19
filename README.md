# orca-fabrouter

An OrcaSlicer plugin that sends the current plate's model to
[FabRouter](https://github.com/FabRouter/fabrouter) for a 3D-printing
manufacturability check (FDM or SLS/MJF) and a rough price, and shows the
result in a dialog. Nothing is sent anywhere until the user clicks a
button.

## What it does

1. **Options dialog** -- pick the process (FDM or SLS/MJF), quantity, and
   buyer country. Nothing is sent to FabRouter before you click
   "Check & price".
2. **Export** -- reads the model currently loaded in OrcaSlicer via the
   documented `orca.host` plugin API and builds a binary STL in world
   coordinates, in pure Python. If the result is over FabRouter's 3 MB
   limit, the plugin refuses with a clear message instead of sending it.
3. **Check** -- calls FabRouter's `check_part` for the chosen process:
   pass/warn/fail issues, each with its `fix` text.
4. **Price** -- calls FabRouter's `estimate_cost` for the same process,
   quantity and country: a rough price range and lead time. **These are
   estimates, not quotes -- real prices commonly differ by ±50%.**
5. **Fallback** -- if FDM fails the check or the part is oversize
   (`TOO_BIG`), the plugin also checks SLS/MJF and, if that's worth
   showing, calls `find_makers` for SLS/MJF services that reach the
   buyer's country.

## Install (side-load)

OrcaSlicer's documented local-plugin loader takes one `.py` file (or one
`.whl`) from **Plugins -> Browse plugins (dropdown) -> Install local
plugin**, from the folder `data_dir()/orca_plugins/`. Whether a
side-loaded `.py` can `import` a sibling package folder is **not**
documented, so this repo ships a build step that produces one
self-contained file instead of relying on that:

```bash
python3 scripts/build_plugin.py
# writes dist/fabrouter_orcaslicer_plugin.py
```

Side-load `dist/fabrouter_orcaslicer_plugin.py`. OrcaSlicer will show a
permission prompt naming the one network target the plugin declares
(`https://fabrouter.vbottechnologies.com/mcp`, via
`orca.request_permissions(network_http=[...])`) -- accept it or the
plugin fails to load. No other permission (filesystem, process, sockets)
is requested.

To run it: **Plugins dialog -> Run** on "FabRouter: Check & Price (3D
Printing)".

## Permissions it asks for, and why

| Permission | Why |
|---|---|
| `network_http` to `https://fabrouter.vbottechnologies.com/mcp` only | The only network call the plugin makes: sending the exported mesh to FabRouter's hosted MCP server for the check and the price estimate. |

It does not request filesystem, process, or raw-socket permissions.

## Privacy

- Clicking "Check & price" sends your current model's geometry (as a
  binary STL, built in-memory, never written to disk by this plugin) to
  the **hosted** FabRouter server at `https://fabrouter.vbottechnologies.com/mcp`,
  run by [FabRouter](https://github.com/FabRouter/fabrouter) (Apache-2.0).
  FabRouter's own docs state the hosted server keeps result files for
  about 24 hours and never runs user code.
- Only the process, quantity, and two-letter country code you pick are
  sent alongside the mesh -- no name, email, file path, or other personal
  data.
- The plugin itself stores nothing and makes no other network call.

## Repository layout

```
fabrouter_client/        pure-stdlib MCP client (no deps beyond urllib/json/base64/struct)
  client.py               call_tool() + check_part()/estimate_cost()/find_makers() wrappers
  stl_export.py           binary-STL writer + 4x4-matrix transform helpers (no numpy import)
orca_plugin/
  fabrouter_plugin.py     the OrcaSlicer plugin (split-file layout, for readability/testing)
scripts/
  build_plugin.py         inlines the above into one file for side-loading (see Install)
tests/
  test_client.py          unit tests, HTTP fully mocked
  test_stl_export.py      unit tests for the STL writer and matrix math
  test_build_plugin.py    the bundled single-file output stays valid + shim-free
  test_client_live.py     OPT-IN: real call to the hosted server (FABROUTER_LIVE=1)
dist/
  fabrouter_orcaslicer_plugin.py   generated; this is the file you side-load
```

## Running the tests

```bash
python3 -m pytest -q
# 24 passed, 2 skipped   (the 2 skipped are the opt-in live test)

FABROUTER_LIVE=1 python3 -m pytest tests/test_client_live.py -v
# makes one real call to the hosted FabRouter server with a generated STL cube
```

## What is verified vs. unverified

This plugin was built by reading the OrcaSlicer wiki
(`orcaslicer.com/wiki/developer_reference/plugin_development/*`) and the
FabRouter source (`fabrouter/src/fabrouter/server.py`,
`fabrouter/llms.txt`) -- **no real OrcaSlicer install was available to run
this plugin against**, so the FabRouter-calling half is fully tested
(including one live call to the hosted server) while the OrcaSlicer-glue
half is grounded in the docs but not exercised end to end.

**Verified directly against FabRouter's own source/docs and a live call:**
- `check_part(process, step_base64, ...)` and `estimate_cost(process, step_base64, quantity, country, ...)`
  signatures, `fabrouter/src/fabrouter/server.py:552-581` and `:1684-1743`.
  `step_base64` max 3 MB (`fabrouter/src/fabrouter/server.py:143`); STL/3MF
  meshes only work for `fdm`/`sls_mjf` (same file, `:565-566`).
- `check_part`'s return shape `{"ok": bool, "issues": [{code, severity,
  message, fix, location_mm?}], "facts": {...}}`, severities
  `error`/`warning`/`info` (`fabrouter/src/fabrouter/checker.py:4,41,56`).
- `estimate_cost`'s return shape, `unit_price`/`total` as `[low, high]`
  ranges, `currency`, `lead_time_business_days`
  (`fabrouter/src/fabrouter/pricing.py:783-809`).
- `find_makers`'s signature and return shape
  (`fabrouter/src/fabrouter/server.py:613-674`).
- The MCP JSON-RPC calling convention (headers, `_meta`, tools/call
  envelope, SSE-or-JSON response) -- this is exactly what the task brief
  specified as "verified working today"; `fabrouter_client/client.py` was
  then exercised against the real hosted server (see "Live call result"
  below).

**Verified against the OrcaSlicer wiki, not run:**
- `orca.plugin` decorator / `orca.base` / `register_capabilities()` /
  `orca.register_capability(cls)` --
  `plugin_development/api_reference/registry.html`.
- `orca.request_permissions(network_http=[...], ...)` and its permission
  names (`fs_read`, `fs_readwrite`, `network_http`, `network_socket`,
  `process`, `threading`) -- same page, and
  `plugin_development/plugin_audit_hook.html` for the categories and the
  explicit caveat **"this is an interactive permission system, not a
  sandbox."**
- The `script` capability: `orca.script.ScriptPluginCapabilityBase`,
  `get_name()`, `execute(self) -> ExecutionResult`, triggered from
  "Plugins dialog -> Run" -- `plugin_development/api_reference/script.html`.
- `orca.ExecutionResult.success(message="", data="")` and
  `.skipped(message="")` -- `api_reference/registry.html`. (We deliberately
  never call `.failure(status, message, data)`: its `status` parameter is
  an `orca.PluginResult` enum whose member names were not shown on any
  page we read, so guessing one risked a wrong attribute error at load
  time; every error/cancel path uses `.skipped(...)` instead.)
- `orca.host.model().objects()` -> `ModelObject.volumes()` /
  `.instances()`, `ModelVolume.mesh()` -> `TriangleMesh` with
  `vertices()`/`triangles()` (zero-copy numpy arrays, local to the
  volume), `ModelVolume.matrix()` / `ModelInstance.matrix()` as 4x4
  arrays -- `api_reference/host.html`. The page's own worked example
  computes world space as `instance.matrix() @ volume.matrix()`, which
  `_mesh_world_triangles()` in `orca_plugin/fabrouter_plugin.py` uses
  verbatim.
- `orca.host.ui.message(text, title=, buttons=, icon=)` and
  `orca.host.ui.show_dialog(html=, title=, width=, height=)` (returns the
  HTML page's `orca.submit(obj)` payload, or `None` if dismissed) --
  `api_reference/host_ui.html`.
- The PEP 723 metadata header with a `[tool.orcaslicer.plugin]` table
  (`name`, `description`, `author`, `version`; `dependencies` and
  `requires-python` at the TOML root) --
  `plugin_development/plugin_development.html`. The *complete* field list
  was not shown on any page we read, so the header here uses only the
  fields that page named.

**Explicitly unverified / inferred -- flagged in code comments too:**
- **No documented STL/3MF exporter.** Every page we read for `orca.host`
  describes the mesh as a vertex/triangle *graph*, not an export call.
  `fabrouter_client/stl_export.py` builds the binary STL directly from
  that graph instead of calling an undocumented exporter -- this is the
  single biggest place a real OrcaSlicer install could surface a
  surprise (e.g. a different matrix convention, or a model graph that
  isn't iterable the way the docs' one worked example suggests).
- **No "current plate" accessor.** `orca.host.model().objects()` returns
  every object in the model; none of the pages we read describe filtering
  to the objects on one plate. The plugin therefore exports **every**
  object/instance currently in the model, not just the active plate --
  stated plainly in the plugin's own docstring and in `execute()`'s
  comments, not silently assumed.
- **Side-loading a multi-file plugin.** Whether OrcaSlicer's local-plugin
  loader preserves a sibling package folder next to a side-loaded `.py`
  is not documented either way. `scripts/build_plugin.py` sidesteps the
  question by shipping one inlined file (see "Install" above) rather than
  betting the plugin's ability to load on an unverified assumption.
- Button-click wiring inside `show_dialog`'s HTML (`orca.submit(obj)`) is
  documented for the *Pages* capability's JS bridge
  (`orca.postMessage`/`onMessage`/`submit`/`close`); the *Script*
  capability's `host_ui.html` page describes `show_dialog` returning that
  same payload but does not show a full worked HTML example the way the
  Pages page does, so the options form's JS in `fabrouter_plugin.py` is a
  reasonable extrapolation from the documented bridge, not a copy of a
  shown example.
- Whether `execute()` blocking the UI thread for the few seconds of an
  HTTP round trip is acceptable in practice (the docs warn generically
  that a slow `execute()` "freezes the UI" and suggest a background
  thread + `create_window` for long work) is left as a known rough edge,
  noted in a code comment, rather than engineered around with an
  unverified threading API.

If any of the "unverified" items turn out wrong against a real
OrcaLicer install, the fix is localized to `orca_plugin/fabrouter_plugin.py`
(re-run `scripts/build_plugin.py` after editing it) -- `fabrouter_client/`
is independent of OrcaSlicer entirely and already has its own tests.

## Live call result (for the record)

Run 2026-12-19 against `https://fabrouter.vbottechnologies.com/mcp` with a
generated 20 mm STL cube (`fabrouter_client.stl_export.make_cube_stl_bytes`),
no personal data:

```
check_part(process="fdm")       -> ok=True, 0 issues
estimate_cost(process="fdm")    -> USD, unit_price=[15.0, 29.16], total=[15, 29.16]
```

## License

Apache-2.0 -- see [LICENSE](LICENSE). FabRouter itself
(https://github.com/FabRouter/fabrouter) is also Apache-2.0.
