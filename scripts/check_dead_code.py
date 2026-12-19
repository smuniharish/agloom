"""Check Python declarations using Vulture's AST analysis."""

import argparse
import subprocess
import tomllib
from pathlib import Path

from vulture import Vulture

_ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--advisory",
        action="store_true",
        help="Also show low-confidence findings outside the library and tooling.",
    )
    args = parser.parse_args()
    config = tomllib.loads((_ROOT / ".github" / "dead-code.toml").read_text("utf-8"))
    files = subprocess.run(
        [
            "git",
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            "--",
            "*.py",
        ],
        cwd=_ROOT,
        check=True,
        capture_output=True,
    ).stdout.decode("utf-8")
    paths = [_ROOT / file for file in files.rstrip("\0").split("\0") if file]
    scanner = Vulture(ignore_decorators=config["ignore-decorators"])
    scanner.scavenge(paths)
    if scanner.exit_code:
        return scanner.exit_code

    full_scan = tuple(config["full-confidence-scan"])
    exceptions = config["exceptions"]
    failed = False
    for finding in scanner.get_unused_code(min_confidence=60):
        path = finding.filename.relative_to(_ROOT).as_posix()
        if finding.message in exceptions.get(path, {}):
            continue
        if (
            path.startswith(full_scan)
            or finding.confidence >= config["default-confidence"]
        ):
            print(finding.get_report())
            failed = True
        elif args.advisory:
            print(f"Advisory: {finding.get_report()}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
