from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from pathlib import Path


def test_pyproject_has_no_pyln_dependencies() -> None:
    pyproject = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))

    extras = pyproject["project"]["optional-dependencies"]

    assert "pyln" not in extras
    assert extras["cln"] == []


def test_source_does_not_import_pyln_protocol_modules() -> None:
    forbidden = (
        "pyln" + ".proto",
        "pyln" + ".spec",
        "pyln" + "-bolt",
        "pyln" + "-proto",
    )
    paths = list(Path("src").rglob("*.py"))

    offenders = {
        str(path): text
        for path in paths
        if (text := path.read_text(encoding="utf-8"))
        and any(pattern in text for pattern in forbidden)
    }

    assert offenders == {}


def test_rust_workspace_has_no_bolt1_wire_codec() -> None:
    forbidden = ("pub fn encode_message", "pub fn decode_message", "Bolt1Error")
    paths = list(Path("crates").rglob("*.rs"))

    offenders = {
        str(path): pattern
        for path in paths
        if "lnptv2-bolt8-transport/src/brontide.rs" not in str(path)
        for pattern in forbidden
        if pattern in path.read_text(encoding="utf-8")
    }

    assert offenders == {}


def test_core_import_does_not_load_runner_packages() -> None:
    script = """
import json
import sys
import lnprototestv2

loaded = sorted(
    name
    for name in sys.modules
    if name.startswith("lnprototestv2.runners")
    or name.startswith("lnprototestv2.transport")
)
print(json.dumps(loaded))
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        text=True,
    )

    assert json.loads(result.stdout) == []


def test_shared_tree_has_no_legacy_cln_transport_names() -> None:
    forbidden = (
        "lnptv2-" + "cln-transport",
        "LNPTV2_" + "CLN_TRANSPORT",
        "lnprototestv2." + "cln_transport",
    )
    roots = _policy_roots()
    paths = [
        path
        for root in roots
        for path in (root.rglob("*") if root.is_dir() else [root])
    ]

    offenders = {
        str(path): pattern
        for path in paths
        if _policy_file(path)
        for pattern in forbidden
        if pattern in path.read_text(encoding="utf-8", errors="ignore")
    }

    assert offenders == {}


def test_custom_bolt8_transport_is_isolated_to_shared_transport() -> None:
    forbidden = ("Brontide" + "Stream", "Noise" + "_XK")
    allowed_paths = {
        "crates/lnptv2-bolt8-transport/src/brontide.rs",
        "crates/lnptv2-bolt8-transport/src/lib.rs",
        "crates/lnptv2-bolt8-transport/src/main.rs",
    }
    roots = _policy_roots()
    paths = [
        path
        for root in roots
        for path in (root.rglob("*") if root.is_dir() else [root])
    ]

    offenders = {
        str(path): pattern
        for path in paths
        if _policy_file(path) and str(path) not in allowed_paths
        for pattern in forbidden
        if pattern in path.read_text(encoding="utf-8", errors="ignore")
    }

    assert offenders == {}


def test_runner_packages_do_not_import_other_runner_packages() -> None:
    runner_root = Path("src/lnprototestv2/runners")
    offenders: dict[str, str] = {}

    for package in ("cln", "dummy", "ldk"):
        package_root = runner_root / package
        forbidden = tuple(
            f"lnprototestv2.runners.{other}"
            for other in ("cln", "dummy", "ldk")
            if other != package
        )
        for path in package_root.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            for pattern in forbidden:
                if pattern in text:
                    offenders[str(path)] = pattern

    assert offenders == {}


def _policy_roots() -> list[Path]:
    return [
        Path("src"),
        Path("tests"),
        Path("docs"),
        Path("crates"),
        Path("README.md"),
        Path("justfile"),
        Path("Cargo.toml"),
    ]


def _policy_file(path: Path) -> bool:
    return (
        path.is_file()
        and ".git" not in path.parts
        and "target" not in path.parts
        and "__pycache__" not in path.parts
    )
