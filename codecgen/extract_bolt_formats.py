"""Extract BOLT message-format CSV from a pinned lightning/bolts revision."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SOURCE_REPO = "https://github.com/lightning/bolts.git"
SOURCE_REVISION = "a3772650d8ebc06acf457fcadf97968ebfc4dfff"
DEFAULT_SOURCE_FILE = "01-messaging.md"


def main() -> None:
    """Run the upstream extractor and write its CSV output."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--bolts-dir", type=Path, default=_env_bolts_dir())
    parser.add_argument("--revision", default=SOURCE_REVISION)
    parser.add_argument("--source-file", default=DEFAULT_SOURCE_FILE)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    csv_text = extract_formats(
        bolts_dir=args.bolts_dir,
        revision=args.revision,
        source_file=args.source_file,
    )
    if args.output is None:
        sys.stdout.write(csv_text)
        return
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(csv_text, encoding="utf-8")


def extract_formats(
    *,
    bolts_dir: Path | None,
    revision: str,
    source_file: str,
) -> str:
    """Return extractor CSV for one BOLT file at the requested revision."""
    with tempfile.TemporaryDirectory(prefix="lnptv2-bolts-") as tmp:
        tmp_path = Path(tmp)
        source_dir = _resolve_bolts_dir(
            bolts_dir=bolts_dir,
            revision=revision,
            tmp_path=tmp_path,
        )
        script_path = tmp_path / "extract-formats.py"
        markdown_path = tmp_path / source_file
        _materialize_revision_file(
            source_dir=source_dir,
            revision=revision,
            source_path="tools/extract-formats.py",
            target_path=script_path,
        )
        _materialize_revision_file(
            source_dir=source_dir,
            revision=revision,
            source_path=source_file,
            target_path=markdown_path,
        )
        result = subprocess.run(  # noqa: S603
            [sys.executable, str(script_path), str(markdown_path)],
            capture_output=True,
            check=True,
            text=True,
        )
        return result.stdout


def _env_bolts_dir() -> Path | None:
    value = os.environ.get("LNPTV2_BOLTS_DIR")
    if value is None:
        return None
    return Path(value)


def _resolve_bolts_dir(
    *,
    bolts_dir: Path | None,
    revision: str,
    tmp_path: Path,
) -> Path:
    if bolts_dir is not None:
        return bolts_dir
    clone_dir = tmp_path / "bolts"
    git = _git()
    subprocess.run(  # noqa: S603
        [
            git,
            "clone",
            "--filter=blob:none",
            "--no-checkout",
            SOURCE_REPO,
            str(clone_dir),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    subprocess.run(  # noqa: S603
        [git, "-C", str(clone_dir), "fetch", "--depth", "1", "origin", revision],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    return clone_dir


def _materialize_revision_file(
    *,
    source_dir: Path,
    revision: str,
    source_path: str,
    target_path: Path,
) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    git = _git()
    result = subprocess.run(  # noqa: S603
        [git, "-C", str(source_dir), "show", f"{revision}:{source_path}"],
        capture_output=True,
        check=True,
    )
    target_path.write_bytes(result.stdout)


def _git() -> str:
    git = shutil.which("git")
    if git is None:
        message = "git is required to extract pinned BOLT formats"
        raise RuntimeError(message)
    return git


if __name__ == "__main__":
    main()
