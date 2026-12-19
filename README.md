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
   `orca.host` plugin API and builds a binary STL in world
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

OrcaSlicer's local-plugin loader takes one `.py` file (or one `.whl`):
**File -> Plugins -> Install local plugin** (in 2.5.4 the button sits at the
top right of the Plugins window). It copies the file into
`data_dir()/orca_plugins/`. Whether a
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

To run it: tick the plugin to activate it, expand its row, and click the
Run arrow on "FabRouter: Check & Price (3D Printing)".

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
  test_plugin_flow.py     the plugin's options -> check -> results flow, against a fake orca module
  test_client_live.py     OPT-IN: real call to the hosted server (FABROUTER_LIVE=1)
dist/
  fabrouter_orcaslicer_plugin.py   generated; this is the file you side-load
```

## Running the tests

```bash
python3 -m pytest -q
# 31 passed, 2 skipped   (the 2 skipped are the opt-in live test)

FABROUTER_LIVE=1 python3 -m pytest tests/test_client_live.py -v
# makes one real call to the hosted FabRouter server with a generated STL cube
```

## What is verified vs. unverified

**Run inside a real OrcaSlicer 2.5.4 (macOS arm64), 2026-12-19:**
- The bundled file installs through Plugins -> Install local plugin, asks for
  network access to the FabRouter URL only, activates, and lists the script
  "FabRouter: Check & Price (3D Printing)" with a Run button.
- That run found two bugs, both fixed and now covered by tests: the bundle
  had a `from __future__` import in the middle of the file (it failed to
  load), and the plugin called `orca.host.ui.show_dialog`, which this
  OrcaSlicer does not have.
- The orca API the plugin uses was read from inside the app (`dir()` and
  docstrings of the `orca` module): `orca.host.ui.create_window(html, title=,
  width=, height=, on_submit=, on_close=, style=)` with
  `WINDOW_MODAL`/`WINDOW_MODELESS`, the page-side `window.orca.submit(obj)`,
  `orca.host.ui.message(...)`, `model().objects()` -> `volumes()` /
  `instances()`, `ModelVolume.is_model_part()`, `ModelInstance.is_printable()`,
  4x4 `matrix()`, and `TriangleMesh.vertices()`/`triangles()`. Reading mesh
  arrays needs numpy, so the metadata declares `dependencies = ["numpy"]`.

**Not yet run end to end in the app:** the options window -> check -> results
window flow with the fixed code, and OrcaSlicer installing numpy from the
metadata. `tests/test_plugin_flow.py` runs that flow, for both the source file
and the bundled file, against a fake `orca` module shaped like the API above.

**Known limitations:**
- No plate filter: the API has `Model.current_plate_index` but no way to tell
  which plate an object is on, so every printable instance in the model is
  exported. Modifiers, support blockers and negative volumes are skipped.
- The FabRouter calls run on the UI thread after you click "Check & price",
  so OrcaSlicer is unresponsive for the few seconds they take. Moving them to
  a thread would need the `threading` permission.
- Not tested on Windows or Linux.

**FabRouter side, checked against its source and a live call:**
`check_part`, `estimate_cost` and `find_makers` signatures and return shapes,
the 3 MB upload limit, and STL being accepted for `fdm`/`sls_mjf`
([server.py](https://github.com/FabRouter/fabrouter/blob/main/src/fabrouter/server.py)).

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
