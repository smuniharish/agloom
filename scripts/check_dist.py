"""Fail when a built wheel or sdist ships too little or too much.

The wheel must contain every module under ``src/agloom`` plus ``py.typed`` and
nothing else outside its ``.dist-info`` directory. The sdist must contain the
package, tests, and release documents, and none of the examples, skills,
documentation sources, or repository tooling.

Run after a build:

    uv build
    uv run python scripts/check_dist.py
"""

from __future__ import annotations

import argparse
import sys
import tarfile
import zipfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_SDIST_REQUIRED = ("pyproject.toml", "README.md", "LICENSE", "CHANGELOG.md")
_SDIST_FORBIDDEN = (
    "examples/",
    "agloom-skills/",
    "docs/",
    "benchmarks/",
    "scripts/",
    ".github/",
    "tests/test_examples.py",
    "tests/test_skill.py",
)


def _expected_modules() -> set[str]:
    package = _ROOT / "src"
    return {
        path.relative_to(package).as_posix()
        for path in (package / "agloom").rglob("*")
        if path.is_file() and path.suffix in {".py", ".typed"}
    }


def _check_wheel(wheel: Path, expected: set[str]) -> list[str]:
    with zipfile.ZipFile(wheel) as archive:
        names = {name for name in archive.namelist() if not name.endswith("/")}
    package = {name for name in names if ".dist-info/" not in name}
    errors = [f"{wheel.name}: missing {name}" for name in sorted(expected - package)]
    errors += [
        f"{wheel.name}: unexpected {name}" for name in sorted(package - expected)
    ]
    return errors


def _check_sdist(sdist: Path, expected: set[str]) -> list[str]:
    with tarfile.open(sdist) as archive:
        names = {
            member.name.split("/", 1)[1]
            for member in archive.getmembers()
            if member.isfile() and "/" in member.name
        }
    required = {f"src/{name}" for name in expected} | set(_SDIST_REQUIRED)
    errors = [f"{sdist.name}: missing {name}" for name in sorted(required - names)]
    errors += [
        f"{sdist.name}: unexpected {name}"
        for name in sorted(names)
        if name.startswith(_SDIST_FORBIDDEN)
    ]
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dist", nargs="?", type=Path, default=_ROOT / "dist")
    args = parser.parse_args()
    wheels = sorted(args.dist.glob("agloom-*.whl"))
    sdists = sorted(args.dist.glob("agloom-*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        print(f"expected one wheel and one sdist in {args.dist}", file=sys.stderr)
        return 1
    expected = _expected_modules()
    errors = _check_wheel(wheels[0], expected) + _check_sdist(sdists[0], expected)
    for error in errors:
        print(error, file=sys.stderr)
    if not errors:
        print(f"{wheels[0].name} and {sdists[0].name}: {len(expected)} files verified")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
