# orca-fabrouter

An OrcaSlicer plugin that answers "can I print this on my own printer, and if
not, who can?". It sends the model loaded in OrcaSlicer to
[FabRouter](https://github.com/FabRouter/fabrouter) for a 3D-printing
manufacturability check and shows the result in the same window. Nothing is
sent anywhere until the user clicks a button.

![FabRouter results in OrcaSlicer 2.5.5 for a part too big for the printer](docs/orcaslicer-results.jpg)

## What it does

The options window has two modes.

**On my own printer** (the default):

1. Fills in the build volume and nozzle of the printer selected in OrcaSlicer
   (`printable_area`, `printable_height` and `nozzle_diameter`, read with
   `orca.host.preset_bundle().full_config_value()`). If they cannot be read,
   it shows editable defaults (256 mm, 0.4 mm) and says so. You can edit the
   values either way.
2. Exports the model (see "Export" below) and calls FabRouter's `check_part`
   for FDM.
3. Re-reads that result for your printer:
   - each printable object is compared with your build volume, lying flat or
     on its side, instead of a print shop's size limit;
   - a wall thinner than your nozzle is an error (the slicer drops it), and a
     wall under two nozzle widths is a warning (one line, weak);
   - other FDM issues (overhangs, small holes and so on) are shown as they are.
4. Shows "Prints on your printer", "...with warnings" or "Will not print well
   on your printer". Only in the last case does it look at print shops: if
   one can make the part as it is (FDM first, then SLS/MJF), you see a price
   for one and the services that ship to your country. If none can, it says so
   and shows no price.

**By a print shop**: the original flow. Pick FDM or SLS/MJF, a quantity and
your country; it shows the check and, if the part passes, a rough price, lead
time and print services. If FDM fails, SLS/MJF is checked too.

**Export**: reads the model through the `orca.host` plugin API and builds a
binary STL in world coordinates, in pure Python. Over FabRouter's 3 MB limit,
the plugin refuses with a clear message instead of sending it.

Prices are **estimates, not quotes -- real prices commonly differ by ±50%.**

## Install

Subscribe to [FabRouter Manufacturability Check](https://cloud.orcaslicer.com/app/plugins/plugin-hub/15771799-80d8-401f-9546-e4ff468a7125)
on the OrcaSlicer Plugin Hub (OrcaSlicer 2.5.4 or later). OrcaSlicer asks you to allow one network address, the
FabRouter server.

### From a file (side-load)

Take `fabrouter_orcaslicer_plugin_any.py` from the
[latest release](https://github.com/FabRouter/fabrouter-orcaslicer/releases/latest), or build it yourself.


OrcaSlicer's local-plugin loader takes one `.py` file (or one `.whl`):
**File -> Plugins -> Install local plugin** (in 2.5.4 the button sits at the
top right of the Plugins window). It copies the file into
`data_dir()/orca_plugins/`. Whether a
side-loaded `.py` can `import` a sibling package folder is **not**
documented, so this repo ships a build step that produces one
self-contained file instead of relying on that:

```bash
python3 scripts/build_plugin.py
# writes dist/fabrouter_orcaslicer_plugin_any.py
```

Side-load `dist/fabrouter_orcaslicer_plugin_any.py`. OrcaSlicer will show a
permission prompt naming the one network target the plugin declares
(`https://fabrouter.vbottechnologies.com/mcp`, via
`orca.request_permissions(network_http=[...])`) -- accept it or the
plugin fails to load. No other permission (filesystem, process, sockets)
is requested.
On first activation OrcaSlicer installs `numpy` for the plugin (declared
in its metadata, downloaded from PyPI by OrcaSlicer's bundled `uv`), which
takes a few seconds.

To run it: tick the plugin to activate it, expand its row, and click the
Run arrow on "FabRouter: Check & Price (3D Printing)".

## Permissions it asks for, and why

| Permission | Why |
|---|---|
| `network_http` to `https://fabrouter.vbottechnologies.com/mcp` only | The only network call the plugin makes: sending the exported mesh to FabRouter's hosted MCP server for the check and the price estimate. |

It does not request filesystem, process, or raw-socket permissions.

## Privacy

- Clicking "Check" sends your current model's geometry (as a
  binary STL, built in-memory, never written to disk by this plugin) to
  the **hosted** FabRouter server at `https://fabrouter.vbottechnologies.com/mcp`,
  run by [FabRouter](https://github.com/FabRouter/fabrouter) (Apache-2.0).
  FabRouter's own docs state the hosted server keeps result files for
  about 24 hours and never runs user code.
- Only the process, quantity, and two-letter country code are sent alongside
  the mesh (your printer's bed size and nozzle stay in the plugin) -- no name, email, file path, or other personal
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
docs/
  orcaslicer-results.jpg  the results window in OrcaSlicer 2.5.5
  icon.png                plugin icon (the FabRouter logo)
  test_client_live.py     OPT-IN: real call to the hosted server (FABROUTER_LIVE=1)
dist/
  fabrouter_orcaslicer_plugin_any.py   generated; this is the file you side-load
                                       (`_any` = any OS, the suffix Orca Cloud expects)
```

## Running the tests

```bash
python3 -m pytest -q
# 41 passed, 2 skipped   (the 2 skipped are the opt-in live test)

FABROUTER_LIVE=1 python3 -m pytest tests/test_client_live.py -v
# makes one real call to the hosted FabRouter server with a generated STL cube
```

## What is verified vs. unverified

**Run inside a real OrcaSlicer 2.5.5 (macOS arm64), 2026-12-28 (home-printer mode):**
- With a Bambu Lab A1 mini selected, the window opened with that printer's own
  180 x 180 x 180 mm build volume and 0.4 mm nozzle.
- A plain 40 x 30 x 12 mm block: "Prints on your printer".
- A block with a 0.3 mm fin: the wall is reported as thinner than the nozzle,
  and no price or print service is offered, because FDM and SLS/MJF shops
  can't make it as it is either.
- The plain block against a printer set to 20 mm: does not fit, with an FDM
  price for one and print services that ship to the chosen country.

**Run inside a real OrcaSlicer 2.5.4 (macOS arm64), 2026-12-19 (print-shop flow):**
- The bundled file installs through Plugins -> Install local plugin, asks for
  network access to the FabRouter URL only, activates, and lists the script
  "FabRouter: Check & Price (3D Printing)" with a Run button.
- End to end on a 40 x 30 x 25 mm block with a 0.4 mm fin: OrcaSlicer
  installed numpy from the metadata by itself (with its bundled `uv`), the
  options window opened, and "Check & price" (FDM, quantity 5, US) showed the
  thin-wall failure with its fix, the FDM price and lead time, the SLS/MJF
  check and price, and five SLS/MJF makers, in the same window. Close works.
- Those runs found and fixed four bugs, now covered by tests: a
  `from __future__` import in the middle of the bundle (it failed to load);
  `orca.host.ui.show_dialog`, which does not exist; `window.orca.submit`,
  which closes the window, so results posted to it were lost; and a second
  window opened from a page callback, which stays blank. Results are now
  posted back into the one window with `window.post()`.
- The orca API the plugin uses was read from inside the app (`dir()` and
  docstrings of the `orca` module): `orca.host.ui.create_window(html, title=,
  width=, height=, on_message=, on_close=, style=)`, the page-side
  `window.orca.postMessage(obj)` / `window.orca.onMessage(cb)`,
  `UiWindow.post(payload)`, `model().objects()` -> `volumes()` /
  `instances()`, `ModelVolume.is_model_part()`, `ModelInstance.is_printable()`,
  4x4 `matrix()`, and `TriangleMesh.vertices()`/`triangles()`. Reading mesh
  arrays needs numpy, so the metadata declares `dependencies = ["numpy"]`.

`tests/test_plugin_flow.py` runs the same flow, for both the source file and
the bundled file, against a fake `orca` module shaped like the API above.

**Known limitations:**
- No plate filter: the API has `Model.current_plate_index` but no way to tell
  which plate an object is on, so every printable instance in the model is
  exported. Modifiers, support blockers and negative volumes are skipped.
- The FabRouter calls run on the UI thread after you click "Check",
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
