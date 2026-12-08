"""Verify an installed Agloom wheel from outside the source tree.

Run with the interpreter of a clean environment the wheel was installed into,
from a working directory outside the repository:

    <venv>/bin/python <repo>/scripts/check_installed.py <expected-version>

It fails unless ``agloom`` is imported from that environment's site-packages
rather than the repository, the installed metadata and ``__version__`` match
the expected version, the package is typed, only package and metadata files
were installed, and every name in ``agloom.__all__`` resolves.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    """Check the installed distribution against the expected version."""
    (expected,) = sys.argv[1:] if argv is None else argv
    errors: list[str] = []
    agloom = importlib.import_module("agloom")
    location = Path(agloom.__file__ or "").resolve()
    if location.is_relative_to(_ROOT) or "site-packages" not in location.parts:
        errors.append(f"agloom was imported from {location}, not an installed wheel")
    distribution = importlib.metadata.distribution("agloom")
    versions = {
        "metadata": distribution.version,
        "agloom.__version__": agloom.__version__,
    }
    errors += [
        f"{source} is {version}, expected {expected}"
        for source, version in versions.items()
        if version != expected
    ]
    if not (location.parent / "py.typed").is_file():
        errors.append("py.typed is not installed")
    installed = [str(path) for path in distribution.files or ()]
    errors += [
        f"unexpected installed file {path}"
        for path in installed
        if not path.startswith(("agloom/", f"agloom-{distribution.version}.dist-info/"))
    ]
    if list(distribution.entry_points):
        errors.append(f"undeclared entry points {list(distribution.entry_points)}")
    errors += [
        f"agloom.{name} does not resolve"
        for name in agloom.__all__
        if getattr(agloom, name, None) is None
    ]
    for error in errors:
        print(error, file=sys.stderr)
    if not errors:
        print(
            f"agloom {expected} installed at {location.parent} with "
            f"{len(agloom.__all__)} public names"
        )
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
