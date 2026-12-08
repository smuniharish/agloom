"""scripts/check_dist.py accepts the real build and rejects every defect class."""

from __future__ import annotations

import dataclasses
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tarfile
import warnings
import zipfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]

Entries = list[tuple[str, bytes]]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_dist", ROOT / "scripts" / "check_dist.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check_dist = _load()


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    out = tmp_path_factory.mktemp("dist")
    uv = os.environ.get("UV") or shutil.which("uv")
    assert uv, "uv is required to build the distributions"
    subprocess.run(
        [uv, "build", "--quiet", "--out-dir", str(out), str(ROOT)],
        check=True,
        timeout=300,
    )
    (wheel,) = out.glob("*.whl")
    (sdist,) = out.glob("*.tar.gz")
    return wheel, sdist


@pytest.fixture(scope="module")
def project() -> object:
    return check_dist.load_project(ROOT)


def _wheel(source: Path, target: Path, change: Callable[[Entries], Entries]) -> Path:
    with zipfile.ZipFile(source) as archive:
        entries = [(name, archive.read(name)) for name in archive.namelist()]
    target.parent.mkdir(parents=True, exist_ok=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)  # duplicate names on purpose
        with zipfile.ZipFile(target, "w") as archive:
            for name, data in change(entries):
                archive.writestr(name, data)
    return target


def _sdist(
    source: Path,
    target: Path,
    change: Callable[[Entries], Entries],
    extra: Callable[[tarfile.TarFile], None] | None = None,
) -> Path:
    with tarfile.open(source) as archive:
        entries = [
            (member.name, archive.extractfile(member).read())  # type: ignore[union-attr]
            for member in archive.getmembers()
            if member.isfile()
        ]
    target.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(target, "w:gz") as archive:
        for name, data in change(entries):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        if extra:
            extra(archive)
    return target


def _without(suffix: str) -> Callable[[Entries], Entries]:
    return lambda entries: [entry for entry in entries if not entry[0].endswith(suffix)]


def _adding(name: str, data: bytes = b"x") -> Callable[[Entries], Entries]:
    return lambda entries: [*entries, (name, data)]


def _replacing(suffix: str, old: bytes, new: bytes) -> Callable[[Entries], Entries]:
    return lambda entries: [
        (name, data.replace(old, new) if name.endswith(suffix) else data)
        for name, data in entries
    ]


def test_the_real_build_passes(built, project, capsys) -> None:
    wheel, sdist = built
    assert check_dist.check_wheel(wheel, project) == []
    assert check_dist.check_sdist(sdist, project) == []
    assert check_dist.main([str(wheel.parent), "--root", str(ROOT)]) == 0
    assert "package files and" in capsys.readouterr().out


def test_the_inventory_follows_pyproject(project) -> None:
    assert "agloom/__init__.py" in project.modules
    assert "agloom/py.typed" in project.modules
    assert "tests/test_policy.py" in project.tests
    assert "tests/conftest.py" in project.tests
    for excluded in ("test_examples.py", "test_skill.py", "test_check_dist.py"):
        assert f"tests/{excluded}" not in project.tests
    assert not any("__pycache__" in name for name in project.modules | project.tests)


@pytest.mark.parametrize(
    "missing",
    [
        "/SECURITY.md",
        "/CHANGELOG.md",
        "/LICENSE",
        "/README.md",
        "/PKG-INFO",
        "/tests/test_policy.py",
        "/tests/conftest.py",
        "/src/agloom/__init__.py",
        "/src/agloom/py.typed",
    ],
)
def test_sdists_must_ship_every_mandatory_file(built, project, tmp_path, missing):
    sdist = _sdist(built[1], tmp_path / built[1].name, _without(missing))
    assert f"{sdist.name}: missing {missing[1:]}" in check_dist.check_sdist(
        sdist, project
    )


@pytest.mark.parametrize("missing", ["agloom/__init__.py", "agloom/py.typed"])
def test_wheels_must_ship_the_whole_package(built, project, tmp_path, missing):
    wheel = _wheel(built[0], tmp_path / built[0].name, _without(missing))
    assert f"{wheel.name}: missing {missing}" in check_dist.check_wheel(wheel, project)


@pytest.mark.parametrize(
    "name",
    [
        "agloom/__pycache__/agent.cpython-314.pyc",
        "agloom/agent.pyc",
        "agloom/.pytest_cache/v/cache/lastfailed",
        "agloom/.venv/pyvenv.cfg",
        "agloom/.env",
        "agloom/.env.local",
        "agloom/id_rsa",
        "agloom/server.pem",
        "agloom/.pypirc",
        "agloom/credentials.json",
        "agloom/state.sqlite",
        "agloom/agloom.db-wal",
        "agloom/run.log",
        "agloom/build/lib/agloom/agent.py",
        "agloom/dist/agloom-3.0.0-py3-none-any.whl",
        "agloom/agloom.egg-info/PKG-INFO",
        "agloom/node_modules/x/index.js",
        "agloom/.DS_Store",
        "agloom/notes.md~",
    ],
)
def test_generated_and_secret_files_are_prohibited(
    built, project, tmp_path, name
) -> None:
    wheel = _wheel(built[0], tmp_path / built[0].name, _adding(name))
    assert f"{wheel.name}: prohibited {name}" in check_dist.check_wheel(wheel, project)
    in_sdist = f"agloom-3.0.0/src/{name}"
    sdist = _sdist(built[1], tmp_path / built[1].name, _adding(in_sdist))
    assert f"{sdist.name}: prohibited {in_sdist}" in check_dist.check_sdist(
        sdist, project
    )


@pytest.mark.parametrize(
    "name",
    [
        "examples/01_basic.py",
        "docs/index.md",
        "agloom-skills/skills/agloom/SKILL.md",
        "scripts/check_dist.py",
        ".github/workflows/ci.yml",
        "tests/test_examples.py",
        "tests/stray_artifact.json",
    ],
)
def test_sdists_reject_repository_only_files(built, project, tmp_path, name) -> None:
    sdist = _sdist(built[1], tmp_path / built[1].name, _adding(f"agloom-3.0.0/{name}"))
    errors = check_dist.check_sdist(sdist, project)
    assert any(error.endswith(name) for error in errors), errors


def test_wheels_reject_files_outside_the_package(built, project, tmp_path) -> None:
    wheel = _wheel(built[0], tmp_path / built[0].name, _adding("tests/test_agent.py"))
    assert f"{wheel.name}: unexpected tests/test_agent.py" in check_dist.check_wheel(
        wheel, project
    )
    extra = "agloom-3.0.0.dist-info/entry_points.txt"
    wheel = _wheel(built[0], tmp_path / "b" / built[0].name, _adding(extra))
    errors = check_dist.check_wheel(wheel, project)
    assert any("unexpected entry_points.txt" in error for error in errors), errors


def test_duplicate_entries_are_rejected(built, project, tmp_path) -> None:
    def duplicate(entries: Entries) -> Entries:
        return [*entries, next(e for e in entries if e[0].endswith("/__init__.py"))]

    wheel = _wheel(built[0], tmp_path / built[0].name, duplicate)
    errors = check_dist.check_wheel(wheel, project)
    assert any("duplicate entry agloom/" in e for e in errors), errors
    sdist = _sdist(built[1], tmp_path / built[1].name, duplicate)
    errors = check_dist.check_sdist(sdist, project)
    assert any("duplicate entry agloom-3.0.0/src/agloom" in e for e in errors), errors


@pytest.mark.parametrize(
    "name",
    [
        "../evil.py",
        "agloom/../../evil.py",
        "/etc/evil.py",
        "C:/evil.py",
        "agloom\\evil.py",
        "agloom//evil.py",
        "agloom/./evil.py",
        "agloom/evil\x01.py",
    ],
)
def test_unsafe_archive_paths_are_rejected(built, project, tmp_path, name) -> None:
    sdist = _sdist(built[1], tmp_path / built[1].name, _adding(name))
    errors = check_dist.check_sdist(sdist, project)
    assert any("unsafe path" in error for error in errors), errors
    if "\\" in name and os.sep == "\\":
        return  # zipfile turns the separator into "/" on Windows
    wheel = _wheel(built[0], tmp_path / built[0].name, _adding(name))
    errors = check_dist.check_wheel(wheel, project)
    assert any("unsafe path" in error for error in errors), errors


@pytest.mark.parametrize(
    "kind",
    [
        tarfile.SYMTYPE,
        tarfile.LNKTYPE,
        tarfile.FIFOTYPE,
        tarfile.CHRTYPE,
        tarfile.BLKTYPE,
    ],
)
def test_links_and_special_members_are_rejected(built, project, tmp_path, kind) -> None:
    def link(archive: tarfile.TarFile) -> None:
        info = tarfile.TarInfo("agloom-3.0.0/src/agloom/linked.py")
        info.type = kind
        info.linkname = "/etc/passwd"
        archive.addfile(info)

    sdist = _sdist(built[1], tmp_path / built[1].name, list, extra=link)
    errors = check_dist.check_sdist(sdist, project)
    assert any("linked.py is not a regular file" in error for error in errors)


def _wheel_with_entry(
    built: tuple[Path, Path],
    tmp_path: Path,
    name: str,
    external_attr: int,
    create_system: int = 3,
    data: bytes = b"",
) -> Path:
    wheel = tmp_path / "w" / built[0].name
    _wheel(built[0], wheel, list)
    with zipfile.ZipFile(wheel, "a") as archive:
        info = zipfile.ZipInfo(name)
        info.create_system = create_system
        info.external_attr = external_attr
        archive.writestr(info, data)
    return wheel


@pytest.mark.parametrize(
    ("name", "mode", "create_system", "dos", "reason"),
    [
        ("agloom/linked.py", 0o120777, 3, 0, "is a symbolic link"),
        ("agloom/pipe.py", 0o010644, 3, 0, "is a FIFO"),
        ("agloom/sock.py", 0o140755, 3, 0, "is a socket"),
        ("agloom/disk.py", 0o060660, 3, 0, "is a block device"),
        ("agloom/tty.py", 0o020620, 3, 0, "is a character device"),
        ("agloom/door.py", 0o150644, 3, 0, "has unsupported file type 0o150000"),
        ("agloom/whiteout.py", 0o160644, 3, 0, "has unsupported file type"),
        # A link type is honoured whatever the creator claims to be.
        ("agloom/linked.py", 0o120777, 0, 0, "is a symbolic link"),
        ("agloom/label.py", 0, 0, 0x08, "is an MS-DOS volume label"),
        ("agloom/folder.py", 0o040755, 3, 0x10, "contradicts its name"),
        ("agloom/extra/", 0o100644, 3, 0, "contradicts its name"),
        ("agloom/marked.py", 0, 0, 0x10, "marked as a directory but named as a file"),
    ],
)
def test_wheel_entries_must_be_plain_files_or_directories(
    built, project, tmp_path, name, mode, create_system, dos, reason
) -> None:
    wheel = _wheel_with_entry(
        built, tmp_path, name, (mode << 16) | dos, create_system, b"/etc/passwd"
    )
    errors = check_dist.check_wheel(wheel, project)
    assert any(name in error and reason in error for error in errors), errors


def test_directory_entries_cannot_carry_content(built, project, tmp_path) -> None:
    wheel = _wheel_with_entry(
        built, tmp_path, "agloom/extra/", (0o040755 << 16) | 0x10, data=b"payload"
    )
    errors = check_dist.check_wheel(wheel, project)
    assert any("agloom/extra/ is a directory with content" in e for e in errors)


@pytest.mark.parametrize(
    ("name", "external_attr", "create_system"),
    [
        ("agloom/", (0o040755 << 16) | 0x10, 3),  # Unix directory
        ("agloom/", 0o040755 << 16, 3),  # Unix directory, no MS-DOS bit
        ("agloom/", 0x10, 0),  # Windows directory, no Unix mode
        ("agloom/", 0, 0),  # directory with no type information at all
        ("agloom/__init__.py", 0o100644 << 16, 3),  # Unix regular file
        ("agloom/__init__.py", 0o644 << 16, 3),  # permissions without a type
        ("agloom/__init__.py", 0x20, 0),  # Windows file, archive bit only
        ("agloom/__init__.py", 0, 0),  # no attributes at all
        ("agloom/__init__.py", 0x01, 11),  # read-only file from an NTFS creator
    ],
)
def test_plain_entries_from_any_creator_are_accepted(
    name, external_attr, create_system
) -> None:
    info = zipfile.ZipInfo(name)
    info.create_system = create_system
    info.external_attr = external_attr
    assert check_dist._zip_entry_problem(info) is None


def test_windows_built_wheels_are_accepted(built, project, tmp_path) -> None:
    def windows(source: Path, target: Path) -> None:
        with zipfile.ZipFile(source) as src, zipfile.ZipFile(target, "w") as out:
            for original in src.infolist():
                info = zipfile.ZipInfo(original.filename, original.date_time)
                info.create_system = 0
                info.external_attr = 0x10 if original.is_dir() else 0x20
                out.writestr(info, src.read(original))

    target = tmp_path / "win" / built[0].name
    target.parent.mkdir()
    windows(built[0], target)
    assert check_dist.check_wheel(target, project) == []


def test_sdists_need_a_single_top_level_directory(built, project, tmp_path) -> None:
    sdist = _sdist(built[1], tmp_path / built[1].name, _adding("other/README.md"))
    errors = check_dist.check_sdist(sdist, project)
    assert f"{sdist.name}: other/README.md is outside agloom-3.0.0/" in errors


@pytest.mark.parametrize(
    ("field", "old", "new"),
    [
        ("Name", b"Name: agloom", b"Name: agloom-fork"),
        ("Version", b"Version: 3.0.0", b"Version: 3.0.1"),
        ("Requires-Python", b"Requires-Python: >=3.12", b"Requires-Python: >=3.8"),
        ("License-Expression", b"License-Expression: Apache-2.0", b"X-Removed: x"),
    ],
)
def test_metadata_must_match_the_project(
    built, project, tmp_path, field, old, new
) -> None:
    wheel = _wheel(
        built[0], tmp_path / built[0].name, _replacing("/METADATA", old, new)
    )
    errors = check_dist.check_wheel(wheel, project)
    assert any(f"METADATA: {field} is" in error for error in errors), errors
    sdist = _sdist(
        built[1], tmp_path / built[1].name, _replacing("/PKG-INFO", old, new)
    )
    errors = check_dist.check_sdist(sdist, project)
    assert any(f"PKG-INFO: {field} is" in error for error in errors), errors


def test_wheel_tags_and_records_are_verified(built, project, tmp_path) -> None:
    wheel = _wheel(
        built[0],
        tmp_path / "tag" / built[0].name,
        _replacing("/WHEEL", b"py3-none-any", b"cp314-cp314-linux_x86_64"),
    )
    errors = check_dist.check_wheel(wheel, project)
    assert any("WHEEL tags are" in error for error in errors), errors

    tampered = _wheel(
        built[0],
        tmp_path / "hash" / built[0].name,
        _replacing("agloom/__init__.py", b"__version__", b"__VERSION__"),
    )
    errors = check_dist.check_wheel(tampered, project)
    assert any("hash mismatch for agloom/__init__.py" in e for e in errors), errors

    unlisted = _wheel(
        built[0], tmp_path / "record" / built[0].name, _without(".dist-info/RECORD")
    )
    errors = check_dist.check_wheel(unlisted, project)
    assert any("missing RECORD" in error for error in errors), errors


def test_versions_must_agree(built, project, tmp_path) -> None:
    other = dataclasses.replace(project, version="3.0.1")
    errors = check_dist.check_wheel(built[0], other) + check_dist.check_sdist(
        built[1], other
    )
    assert f"{built[0].name}: expected agloom-3.0.1-py3-none-any.whl" in errors
    assert f"{built[1].name}: expected agloom-3.0.1.tar.gz" in errors
    assert any("agloom-3.0.1.dist-info/: missing METADATA" in e for e in errors)
    assert (
        f"{built[1].name}: top-level directory is agloom-3.0.0, not agloom-3.0.1"
        in errors
    )
    assert any("PKG-INFO: Version is ['3.0.0']" in error for error in errors)

    shipped = _sdist(
        built[1],
        tmp_path / "pyproject" / built[1].name,
        _replacing("/pyproject.toml", b'version = "3.0.0"', b'version = "2.9.0"'),
    )
    errors = check_dist.check_sdist(shipped, project)
    assert any("pyproject.toml does not match" in error for error in errors), errors


def test_release_documents_must_name_the_version(built, project, tmp_path) -> None:
    changelog = _sdist(
        built[1],
        tmp_path / "changelog" / built[1].name,
        _replacing("/CHANGELOG.md", b"3.0.0", b"9.9.9"),
    )
    errors = check_dist.check_sdist(changelog, project)
    assert any("CHANGELOG.md has no entry for 3.0.0" in e for e in errors), errors

    security = _sdist(
        built[1],
        tmp_path / "security" / built[1].name,
        _replacing("/SECURITY.md", b"| 3.0.0 |", b"| 9.9.9 |"),
    )
    errors = check_dist.check_sdist(security, project)
    assert any("SECURITY.md supported versions" in e for e in errors), errors


def test_corrupt_archives_are_reported(built, project, tmp_path) -> None:
    wheel = tmp_path / built[0].name
    wheel.write_bytes(built[0].read_bytes()[:200])
    assert check_dist.check_wheel(wheel, project)[-1].startswith(
        f"{wheel.name}: unreadable wheel"
    )
    sdist = tmp_path / built[1].name
    sdist.write_bytes(built[1].read_bytes()[:-200])
    assert check_dist.check_sdist(sdist, project)[-1].startswith(
        f"{sdist.name}: unreadable sdist"
    )


def test_main_needs_exactly_one_of_each(built, tmp_path, capsys) -> None:
    assert check_dist.main([str(tmp_path), "--root", str(ROOT)]) == 1
    shutil.copy(built[0], tmp_path)
    shutil.copy(built[1], tmp_path)
    (tmp_path / "agloom-2.0.0-py3-none-any.whl").write_bytes(b"")
    assert check_dist.main([str(tmp_path), "--root", str(ROOT)]) == 1
    assert "expected one wheel and one sdist" in capsys.readouterr().err


def test_main_reports_failures(built, tmp_path, capsys) -> None:
    _wheel(built[0], tmp_path / built[0].name, _adding("agloom/.env"))
    shutil.copy(built[1], tmp_path)
    assert check_dist.main([str(tmp_path), "--root", str(ROOT)]) == 1
    assert "prohibited agloom/.env" in capsys.readouterr().err
