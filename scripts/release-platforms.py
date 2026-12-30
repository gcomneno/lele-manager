#!/usr/bin/env python3
"""Resolve and enforce the native distribution scope for a release version."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10; supplied by the dev extra.
    import tomli as tomllib


ROOT = Path(__file__).resolve().parents[1]
# Release-specific maintainer decision: no unqualified macOS archive for 1.14.0.
# Other versions retain the existing three-platform contract.
PLATFORMS = (
    ("ubuntu-latest", "Linux", "x86_64.tar.gz"),
    ("macos-latest", "macOS", "arm64.zip"),
    ("windows-latest", "Windows", "x86_64.zip"),
)


def release_plan(version: str) -> tuple[list[dict[str, str]], list[str]]:
    selected = [
        row for row in PLATFORMS if not (version == "1.14.0" and row[1] == "macOS")
    ]
    matrix = [
        {"os": os_name, "platform": platform} for os_name, platform, _ in selected
    ]
    assets = [
        f"LeLe-Manager-v{version}-{platform}-{suffix}" for _, platform, suffix in selected
    ]
    return matrix, assets


def verify_assets(directory: Path, expected: list[str]) -> None:
    entries = list(directory.iterdir())
    actual = sorted(entry.name for entry in entries)
    if actual != sorted(expected):
        raise ValueError(
            f"Native asset set mismatch: expected={sorted(expected)}, actual={actual}"
        )
    for entry in entries:
        if entry.is_symlink() or not entry.is_file() or entry.stat().st_size == 0:
            raise ValueError(f"Invalid native asset: {entry.name}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "verify"))
    parser.add_argument("--directory", type=Path, default=Path("release-assets"))
    args = parser.parse_args()
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = str(project["project"]["version"])
    ref = os.environ.get("GITHUB_REF_NAME")
    if os.environ.get("GITHUB_REF_TYPE") == "tag" and ref != f"v{version}":
        raise SystemExit(f"Tag/package version mismatch: tag={ref!r}, package={version!r}")
    matrix, assets = release_plan(version)
    if args.action == "plan":
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print("matrix=" + json.dumps({"include": matrix}), file=output)
        print(f"Native release plan for {version}: {assets}")
    else:
        verify_assets(args.directory, assets)
        print(f"Verified exact native asset set for {version}: {assets}")


if __name__ == "__main__":
    main()
