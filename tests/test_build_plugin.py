"""The bundled single-file plugin (scripts/build_plugin.py's output) must
stay syntactically valid and must not retain the split-file import shim.
"""

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import build_plugin  # noqa: E402


def test_build_produces_valid_python():
    source = build_plugin.build()
    ast.parse(source)  # raises SyntaxError if malformed
    # compile() also enforces rules ast.parse does not, such as __future__ imports only at the top.
    compile(source, "fabrouter_orcaslicer_plugin_any.py", "exec")


def test_build_strips_sibling_package_import():
    source = build_plugin.build()
    assert "BUILD:STRIP" not in source
    assert "from fabrouter_client import" not in source
    assert "import orca" in source


def test_build_defines_fx_and_stl_export_namespaces():
    source = build_plugin.build()
    assert "fx = _types.SimpleNamespace(" in source
    assert "stl_export = _types.SimpleNamespace(" in source


def test_build_puts_plugin_metadata_first():
    source = build_plugin.build()
    assert source.startswith("# /// script\n")
    assert source.count("# /// script") == 1
    assert source.index('# dependencies = ["numpy"]') < source.index("# Auto-generated")
