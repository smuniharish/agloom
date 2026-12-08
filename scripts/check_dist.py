"""Fail when a built wheel or sdist is incomplete, polluted, or inconsistent.

The checks enforce the packaging design declared in ``pyproject.toml``:

- the wheel holds exactly the ``src/agloom`` modules and ``py.typed`` plus a
  ``.dist-info`` directory whose METADATA, WHEEL, RECORD, and license match the
  project, and every RECORD hash and size is verified;
- the sdist holds, under a single ``agloom-<version>/`` directory, the same
  package files, every test except the ``source-exclude`` ones, and the release
  documents (README, LICENSE, CHANGELOG, SECURITY), with PKG-INFO and the
  shipped ``pyproject.toml`` matching the project;
- neither archive contains caches, bytecode, virtual environments, build
  outputs, nested archives, environment or credential files, databases, logs,
  or editor files, or anything else outside that inventory (examples, skills,
  documentation sources, scripts, CI); every entry is a regular file or
  directory with a relative, normalized path that appears once;
- the version agrees across the file names, both metadata files, the CHANGELOG,
  and the SECURITY supported-versions table.

Package modules and tests are discovered from the source tree, so adding one
needs no change here; shipping a new kind of top-level file does.

Run after a build:

    uv build
    uv run --no-project python scripts/check_dist.py
"""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import re
import stat
import sys
import tarfile
import tomllib
import zipfile
import zlib
from collections import Counter
from dataclasses import dataclass
from email.parser import HeaderParser
from fnmatch import fnmatchcase
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent

# Top-level sdist files besides src/ and tests/. uv_build keeps the
# pyproject.toml it read as pyproject.toml.orig next to its normalized copy.
_SDIST_REQUIRED = frozenset(
    {
        "PKG-INFO",
        "pyproject.toml",
        "README.md",
        "LICENSE",
        "CHANGELOG.md",
        "SECURITY.md",
    }
)
_SDIST_OPTIONAL = frozenset({"pyproject.toml.orig"})
_DIST_INFO_REQUIRED = frozenset({"METADATA", "WHEEL", "RECORD", "licenses/LICENSE"})

# Matched case-insensitively against every directory component of an entry.
_PROHIBITED_DIRS = (
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".pyrefly",
    ".hypothesis",
    ".tox",
    ".nox",
    ".venv",
    "venv",
    "site-packages",
    "node_modules",
    ".git",
    ".github",
    ".idea",
    ".vscode",
    "htmlcov",
    ".eggs",
    "*.egg-info",
    "build",
    "dist",
)
# Matched case-insensitively against the file name of an entry.
_PROHIBITED_FILES = (
    "*.py[cod]",
    "*.so",
    "*.dll",
    "*.dylib",
    ".env",
    ".env.*",
    "*.env",
    ".coverage",
    ".coverage.*",
    "coverage.xml",
    "coverage.json",
    "*.log",
    "*.log.*",
    "*.tmp",
    "*.bak",
    "*.swp",
    "*.swo",
    "*~",
    ".ds_store",
    "thumbs.db",
    "desktop.ini",
    "*.db",
    "*.db-*",
    "*.sqlite",
    "*.sqlite3",
    "*.pem",
    "*.key",
    "*.crt",
    "*.p12",
    "*.pfx",
    "*.jks",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    ".netrc",
    ".pypirc",
    ".npmrc",
    "credentials",
    "credentials.*",
    "secrets.*",
    "*.whl",
    "*.tar",
    "*.tar.*",
    "*.tgz",
    "*.zip",
    "*.egg",
)


@dataclass(frozen=True)
class Project:
    """What the distributions must contain, read from the source tree."""

    name: str
    version: str
    summary: str
    requires_python: str
    license: str
    modules: frozenset[str]
    tests: frozenset[str]

    @property
    def stem(self) -> str:
        """The normalized distribution name and version used in file names."""
        return f"{re.sub(r'[-_.]+', '_', self.name).lower()}-{self.version}"


def load_project(root: Path) -> Project:
    """Read the expected inventory and metadata from a source tree."""
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    project = data["project"]
    excluded = data["tool"]["uv"]["build-backend"].get("source-exclude", [])
    source = root / "src"
    modules = frozenset(
        name
        for path in (source / "agloom").rglob("*")
        if path.is_file()
        and path.suffix in {".py", ".typed"}
        and not is_prohibited(name := path.relative_to(source).as_posix())
    )
    tests = frozenset(
        name
        for path in (root / "tests").rglob("*")
        if path.is_file()
        and not is_prohibited(name := path.relative_to(root).as_posix())
        and not any(fnmatchcase(name, pattern) for pattern in excluded)
    )
    return Project(
        name=project["name"],
        version=project["version"],
        summary=project["description"],
        requires_python=project["requires-python"],
        license=project["license"],
        modules=modules,
        tests=tests,
    )


def is_prohibited(name: str) -> bool:
    """Whether an archive entry is a cache, secret, build output, or similar."""
    parts = name.lower().rstrip("/").split("/")
    directories = parts if name.endswith("/") else parts[:-1]
    if any(fnmatchcase(part, p) for part in directories for p in _PROHIBITED_DIRS):
        return True
    return not name.endswith("/") and any(
        fnmatchcase(parts[-1], pattern) for pattern in _PROHIBITED_FILES
    )


def _is_safe(name: str) -> bool:
    if not name or name.startswith("/") or "\\" in name:
        return False
    if re.match(r"[A-Za-z]:", name) or any(ord(c) < 32 or ord(c) == 127 for c in name):
        return False
    return all(part not in {"", ".", ".."} for part in name.rstrip("/").split("/"))


def _inventory_errors(label: str, names: list[str]) -> list[str]:
    counts = Counter(name.rstrip("/") for name in names)
    errors = [
        f"{label}: duplicate entry {name}"
        for name, count in sorted(counts.items())
        if count > 1
    ]
    for name in names:
        if not _is_safe(name):
            errors.append(f"{label}: unsafe path {name!r}")
        elif is_prohibited(name):
            errors.append(f"{label}: prohibited {name}")
    return errors


def _set_errors(label: str, expected: set[str], actual: set[str]) -> list[str]:
    return [f"{label}: missing {name}" for name in sorted(expected - actual)] + [
        f"{label}: unexpected {name}" for name in sorted(actual - expected)
    ]


def _metadata_errors(label: str, raw: bytes, project: Project) -> list[str]:
    headers = HeaderParser().parsestr(raw.decode("utf-8"))
    expected = {
        "Name": project.name,
        "Version": project.version,
        "Summary": project.summary,
        "Requires-Python": project.requires_python,
        "License-Expression": project.license,
    }
    errors = [
        f"{label}: {key} is {actual!r}, expected {value!r}"
        for key, value in expected.items()
        if (actual := headers.get_all(key)) != [value]
    ]
    if not headers.get("Metadata-Version"):
        errors.append(f"{label}: Metadata-Version is missing")
    return errors


def _record_errors(label: str, archive: zipfile.ZipFile, record: str) -> list[str]:
    files = {info.filename for info in archive.infolist() if not info.is_dir()}
    try:
        rows = list(csv.reader(io.StringIO(archive.read(record).decode("utf-8"))))
    except (UnicodeDecodeError, csv.Error) as error:
        return [f"{label}: unreadable RECORD ({error})"]
    listed: dict[str, tuple[str, str]] = {}
    errors: list[str] = []
    for row in rows:
        if len(row) != 3:
            errors.append(f"{label}: malformed RECORD row {row!r}")
        elif row[0] in listed:
            errors.append(f"{label}: RECORD lists {row[0]} twice")
        else:
            listed[row[0]] = (row[1], row[2])
    errors += [f"{label}: RECORD omits {name}" for name in sorted(files - set(listed))]
    for name, (digest, size) in sorted(listed.items()):
        if name not in files:
            errors.append(f"{label}: RECORD lists absent {name}")
        elif name != record:
            data = archive.read(name)
            expected = base64.urlsafe_b64encode(hashlib.sha256(data).digest())
            if digest != "sha256=" + expected.decode().rstrip("="):
                errors.append(f"{label}: RECORD hash mismatch for {name}")
            if size != str(len(data)):
                errors.append(f"{label}: RECORD size mismatch for {name}")
    return errors


_UNREADABLE = (
    OSError,
    EOFError,
    zlib.error,
    zipfile.BadZipFile,
    tarfile.TarError,
    UnicodeDecodeError,
    tomllib.TOMLDecodeError,
)


def check_wheel(path: Path, project: Project) -> list[str]:
    """Return every problem with a built wheel."""
    errors: list[str] = []
    if path.name != f"{project.stem}-py3-none-any.whl":
        errors.append(f"{path.name}: expected {project.stem}-py3-none-any.whl")
    try:
        with zipfile.ZipFile(path) as archive:
            return errors + _wheel_errors(path.name, archive, project)
    except _UNREADABLE as error:
        return [*errors, f"{path.name}: unreadable wheel ({error})"]


_SPECIAL_TYPES = {
    stat.S_IFLNK: "is a symbolic link",
    stat.S_IFIFO: "is a FIFO",
    stat.S_IFSOCK: "is a socket",
    stat.S_IFBLK: "is a block device",
    stat.S_IFCHR: "is a character device",
}
_DOS_DIRECTORY = 0x10
_DOS_VOLUME_LABEL = 0x08


def _zip_entry_problem(info: zipfile.ZipInfo) -> str | None:
    """Describe why a ZIP entry is not a plain file or directory, if it is not.

    The high 16 bits of ``external_attr`` carry a Unix ``st_mode``. Unix
    creators always set them, and Python's ``zipfile`` sets them on every
    platform, while archivers that only write MS-DOS attributes leave them at
    zero. A zero file type therefore means "unspecified" and the entry name
    decides; any non-zero type is honoured whatever the creator system, because
    extractors that restore links do not all check it. The low byte carries
    MS-DOS attributes, whose directory bit must agree with the name.
    """
    kind = stat.S_IFMT(info.external_attr >> 16)
    named_dir = info.filename.endswith("/")
    if kind in _SPECIAL_TYPES:
        return _SPECIAL_TYPES[kind]
    if kind not in {0, stat.S_IFREG, stat.S_IFDIR}:
        return f"has unsupported file type {kind:#o}"
    dos = info.external_attr & 0xFF
    if dos & _DOS_VOLUME_LABEL:
        return "is an MS-DOS volume label"
    if named_dir != (kind == stat.S_IFDIR) and kind:
        return "has a file type that contradicts its name"
    if bool(dos & _DOS_DIRECTORY) and not named_dir:
        return "is marked as a directory but named as a file"
    if named_dir and info.file_size:
        return "is a directory with content"
    return None


def _wheel_errors(label: str, archive: zipfile.ZipFile, project: Project) -> list[str]:
    infos = archive.infolist()
    errors = _inventory_errors(label, [info.filename for info in infos])
    errors += [
        f"{label}: {info.filename} {problem}"
        for info in infos
        if (problem := _zip_entry_problem(info))
    ]
    files = {info.filename for info in infos if not info.is_dir()}
    dist_info = f"{project.stem}.dist-info/"
    package = {name for name in files if not name.startswith(dist_info)}
    metadata = {name.removeprefix(dist_info) for name in files - package}
    errors += _set_errors(label, set(project.modules), package)
    errors += _set_errors(f"{label}: {dist_info}", set(_DIST_INFO_REQUIRED), metadata)
    if "METADATA" in metadata:
        raw = archive.read(dist_info + "METADATA")
        errors += _metadata_errors(f"{label}: METADATA", raw, project)
    if "WHEEL" in metadata:
        wheel = HeaderParser().parsestr(archive.read(dist_info + "WHEEL").decode())
        if wheel.get("Root-Is-Purelib") != "true":
            errors.append(f"{label}: WHEEL is not Root-Is-Purelib: true")
        if wheel.get_all("Tag") != ["py3-none-any"]:
            errors.append(f"{label}: WHEEL tags are {wheel.get_all('Tag')!r}")
    if "RECORD" in metadata:
        errors += _record_errors(label, archive, dist_info + "RECORD")
    return errors


def _release_errors(
    label: str, changelog: str, security: str, version: str
) -> list[str]:
    errors: list[str] = []
    headings = re.findall(r"^## \[?([^\]\s]+)\]?", changelog, flags=re.MULTILINE)
    unreleased = re.search(
        r"^## \[Unreleased\][^\n]*\n(.*?)(?=^## |\Z)",
        changelog,
        flags=re.MULTILINE | re.DOTALL,
    )
    named = unreleased and re.search(rf"\b{re.escape(version)}\b", unreleased[1])
    if version not in headings and not named:
        errors.append(f"{label}: CHANGELOG.md has no entry for {version}")
    rows = re.findall(r"^\|\s*([^|]+?)\s*\|", security, flags=re.MULTILINE)
    if not any(
        row == version or (row.endswith(".x") and version.startswith(row[:-1]))
        for row in rows
    ):
        errors.append(f"{label}: SECURITY.md supported versions do not list {version}")
    return errors


def check_sdist(path: Path, project: Project) -> list[str]:
    """Return every problem with a built source distribution."""
    errors: list[str] = []
    if path.name != f"{project.stem}.tar.gz":
        errors.append(f"{path.name}: expected {project.stem}.tar.gz")
    try:
        with tarfile.open(path, "r:gz") as archive:
            return errors + _sdist_errors(path.name, archive, project)
    except _UNREADABLE as error:
        return [*errors, f"{path.name}: unreadable sdist ({error})"]


def _sdist_errors(label: str, archive: tarfile.TarFile, project: Project) -> list[str]:
    members = archive.getmembers()
    errors = _inventory_errors(label, [member.name for member in members])
    tops = {member.name.split("/", 1)[0] for member in members}
    top = tops.pop() if len(tops) == 1 else project.stem
    if top != project.stem:
        errors.append(f"{label}: top-level directory is {top}, not {project.stem}")
    for member in members:
        if not (member.isfile() or member.isdir()):
            errors.append(f"{label}: {member.name} is not a regular file")
        elif member.name != top and not member.name.startswith(f"{top}/"):
            errors.append(f"{label}: {member.name} is outside {top}/")
    files = {
        member.name.removeprefix(f"{top}/"): member
        for member in members
        if member.isfile() and member.name.startswith(f"{top}/")
    }
    required = (
        set(_SDIST_REQUIRED)
        | {f"src/{name}" for name in project.modules}
        | set(project.tests)
    )
    errors += _set_errors(label, required, set(files) - (_SDIST_OPTIONAL - required))

    def read(name: str) -> str | None:
        member = files.get(name)
        stream = archive.extractfile(member) if member else None
        return stream.read().decode("utf-8") if stream else None

    pkg_info = read("PKG-INFO")
    if pkg_info is not None:
        errors += _metadata_errors(f"{label}: PKG-INFO", pkg_info.encode(), project)
    pyproject = read("pyproject.toml")
    if pyproject is not None:
        shipped = tomllib.loads(pyproject).get("project", {})
        if (shipped.get("name"), shipped.get("version")) != (
            project.name,
            project.version,
        ):
            errors.append(f"{label}: pyproject.toml does not match the project")
    changelog, security = read("CHANGELOG.md"), read("SECURITY.md")
    if changelog is not None and security is not None:
        errors += _release_errors(label, changelog, security, project.version)
    return errors


def main(argv: list[str] | None = None) -> int:
    """Check the single wheel and sdist in a directory against a source tree."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dist", nargs="?", type=Path, default=_ROOT / "dist")
    parser.add_argument("--root", type=Path, default=_ROOT)
    args = parser.parse_args(argv)
    wheels = sorted(args.dist.glob("*.whl"))
    sdists = sorted(args.dist.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        print(f"expected one wheel and one sdist in {args.dist}", file=sys.stderr)
        return 1
    project = load_project(args.root)
    errors = check_wheel(wheels[0], project) + check_sdist(sdists[0], project)
    for error in errors:
        print(error, file=sys.stderr)
    if errors:
        return 1
    print(
        f"{wheels[0].name} and {sdists[0].name}: {len(project.modules)} package "
        f"files and {len(project.tests)} test files verified"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
