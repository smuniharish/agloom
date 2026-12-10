from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import threading
import tomllib
from collections.abc import Mapping
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar, Protocol
from uuid import UUID, uuid4

import httpx

INTERNAL_DIRECTORY = ".agloom"
MAX_RELEASE_FILES = 500
MAX_RELEASE_FILE_BYTES = 256_000
GENERATED_DIRECTORIES: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        ".pytest_cache",
        ".ruff_cache",
        "__pycache__",
        "node_modules",
        "dist",
        "build",
        "coverage",
        ".coverage",
    }
)
# A release is source text: these are the only file types a workspace may hold.
RELEASE_FILE_SUFFIXES: frozenset[str] = frozenset(
    {
        ".cfg",
        ".cjs",
        ".css",
        ".csv",
        ".html",
        ".ini",
        ".js",
        ".json",
        ".jsx",
        ".lock",
        ".md",
        ".mjs",
        ".py",
        ".sql",
        ".svg",
        ".toml",
        ".ts",
        ".tsx",
        ".txt",
        ".xml",
        ".yaml",
        ".yml",
    }
)
RELEASE_FILE_NAMES: frozenset[str] = frozenset(
    {".editorconfig", ".gitignore", ".nvmrc", ".prettierrc", ".python-version"}
)
_FINGERPRINT_DOMAIN = b"agloom-studio-release-v1\0"
_FORBIDDEN_PATH_CHARACTERS = frozenset('<>:"|?*\\')
_RESERVED_DEVICE_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{index}" for index in range(1, 10)}
    | {f"lpt{index}" for index in range(1, 10)}
)


class WorkspaceViolation(ValueError):
    pass


class ReleaseInventoryError(WorkspaceViolation):
    """Files that cannot be validated or released; nothing is skipped silently."""

    def __init__(self, problems: list[tuple[str, str]]) -> None:
        self.problems = sorted(problems)
        shown = "; ".join(f"{path}: {reason}" for path, reason in self.problems[:20])
        hidden = len(self.problems) - 20
        suffix = f"; and {hidden} more" if hidden > 0 else ""
        super().__init__(f"the workspace cannot be released: {shown}{suffix}")


class PublicationConflict(WorkspaceViolation):
    """The active workspace changed since the run's base; nothing was published.

    `base` is the release the run builds on, `current` the active release, and
    `paths` the files both changed differently (when a rebase was refused).
    """

    def __init__(
        self,
        message: str,
        *,
        base: str | None = None,
        current: str | None = None,
        paths: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.base = base
        self.current = current
        self.paths = paths


def release_file_problem(name: str) -> str | None:
    """Why a file name cannot be part of a release (`None` when it can)."""
    if name in RELEASE_FILE_NAMES:
        return None
    suffix = os.path.splitext(name)[1].casefold()
    if suffix in RELEASE_FILE_SUFFIXES:
        return None
    return (
        f"the file type {suffix or name!r} is not allowed in a release "
        f"(allowed: {', '.join(sorted(RELEASE_FILE_SUFFIXES | RELEASE_FILE_NAMES))})"
    )


def _text_problem(data: bytes) -> str | None:
    """Why `data` is not releasable text (`None` when it is UTF-8 without NUL)."""
    if b"\0" in data:
        return "file is binary (it contains NUL bytes)"
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return "file is not UTF-8 text"
    return None


def normalize_relative_path(relative: str) -> str:
    """Validate a workspace path and return it in `a/b/c` form.

    Rejects absolute, drive, and UNC paths, `.`/`..`/empty segments, characters
    Windows treats specially (alternate data streams, wildcards), names it
    silently rewrites (trailing dots or spaces), and reserved device names, so
    one path names exactly one file on every platform.
    """
    if not isinstance(relative, str) or not relative:
        raise WorkspaceViolation("path must be non-empty and relative")
    text = relative.replace("\\", "/")
    if text.startswith("/"):
        raise WorkspaceViolation("path must be non-empty and relative")
    parts = text.split("/")
    for part in parts:
        if part in {"", ".", ".."}:
            raise WorkspaceViolation(
                "path escapes the project workspace or has empty segments"
            )
        if any(
            character in _FORBIDDEN_PATH_CHARACTERS or ord(character) < 32
            for character in part
        ):
            raise WorkspaceViolation(f"path contains a forbidden character: {part}")
        if part != part.rstrip(" ."):
            raise WorkspaceViolation(f"path segment ends with a dot or space: {part}")
        if part.split(".", 1)[0].casefold() in _RESERVED_DEVICE_NAMES:
            raise WorkspaceViolation(f"path segment is a reserved device name: {part}")
    return "/".join(parts)


def _is_internal(parts: tuple[str, ...] | list[str]) -> bool:
    return any(part.casefold() == INTERNAL_DIRECTORY for part in parts)


@dataclass(frozen=True)
class ReleaseManifest:
    """The exact files of a release: sorted `(path, sha256)` pairs."""

    files: tuple[tuple[str, str], ...]

    @property
    def paths(self) -> list[str]:
        return [path for path, _ in self.files]

    @property
    def fingerprint(self) -> str:
        """Digest over every path and content hash; additions, edits, and
        deletions all change it."""
        digest = hashlib.sha256(_FINGERPRINT_DOMAIN)
        for path, content_digest in self.files:
            digest.update(path.encode("utf-8"))
            digest.update(b"\0")
            digest.update(content_digest.encode("ascii"))
            digest.update(b"\n")
        return digest.hexdigest()


EMPTY_MANIFEST = ReleaseManifest(())


def _open_no_follow(path: Path) -> int:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    return os.open(path, flags)


def _read_regular(path: Path, limit: int) -> bytes:
    """Read a regular file without following a final symlink, up to `limit` bytes."""
    descriptor = _open_no_follow(path)
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode) or os.path.islink(path):
            raise WorkspaceViolation("not a regular file")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise WorkspaceViolation(f"file exceeds the {limit}-byte text limit")
    return data


def _is_link(entry: os.DirEntry[str]) -> bool:
    return entry.is_symlink() or entry.is_junction()


def scan_release(
    root: Path,
    *,
    max_files: int = MAX_RELEASE_FILES,
    max_bytes: int = MAX_RELEASE_FILE_BYTES,
) -> ReleaseManifest:
    """Inventory every entry under `root` except the top-level `.agloom/`.

    Each file is either part of the manifest (a regular UTF-8 text file of an
    allowed type, without NUL bytes, within the size limit) or the scan fails
    naming it: symlinks, junctions, special files, generated directories,
    unsupported, oversized, or binary files, and paths that are not portable
    are rejected, never skipped. More files than `max_files` fail the scan
    too; a partial inventory is never returned. No link is followed.
    """
    files: list[tuple[str, str]] = []
    problems: list[tuple[str, str]] = []
    pending: list[tuple[Path, str]] = [(root, "")]
    while pending:
        directory, prefix = pending.pop()
        with os.scandir(directory) as entries:
            listing = sorted(entries, key=lambda item: item.name)
        for entry in listing:
            relative = f"{prefix}{entry.name}"
            if not prefix and entry.name == INTERNAL_DIRECTORY:
                if _is_link(entry) or not entry.is_dir(follow_symlinks=False):
                    problems.append((relative, "internal evidence must be a directory"))
                continue
            if _is_link(entry):
                problems.append((relative, "symbolic links are not allowed"))
                continue
            try:
                normalize_relative_path(relative)
            except WorkspaceViolation as error:
                problems.append((relative, str(error)))
                continue
            if entry.name.casefold() == INTERNAL_DIRECTORY:
                problems.append((relative, "the internal directory name is reserved"))
                continue
            if entry.is_dir(follow_symlinks=False):
                if entry.name in GENERATED_DIRECTORIES:
                    problems.append(
                        (relative, "generated directories are not part of a release")
                    )
                else:
                    pending.append((Path(entry.path), f"{relative}/"))
                continue
            if not entry.is_file(follow_symlinks=False):
                problems.append((relative, "special files are not allowed"))
                continue
            problem = release_file_problem(entry.name)
            if problem is not None:
                problems.append((relative, problem))
                continue
            try:
                data = _read_regular(Path(entry.path), max_bytes)
            except WorkspaceViolation as error:
                problems.append((relative, str(error)))
                continue
            except OSError as error:
                problems.append((relative, f"file cannot be read ({error.strerror})"))
                continue
            problem = _text_problem(data)
            if problem is not None:
                problems.append((relative, problem))
                continue
            files.append((relative, hashlib.sha256(data).hexdigest()))
    if len(files) > max_files:
        problems.append(
            (".", f"the workspace has {len(files)} files; the limit is {max_files}")
        )
    if problems:
        raise ReleaseInventoryError(problems)
    return ReleaseManifest(tuple(sorted(files)))


def _fsync_directory(path: Path) -> None:
    """Persist a directory's entries where the platform supports it (POSIX)."""
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _replace_file(path: Path, data: bytes) -> None:
    """Atomically replace `path` with `data` through an exclusive sibling file.

    The rename replaces a link at `path` instead of writing through it.
    """
    temporary = path.with_name(f".{uuid4().hex[:12]}.partial")
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_BINARY", 0)
    )
    descriptor = os.open(temporary, flags, 0o644)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            temporary.unlink()
        raise


def materialize_manifest(
    source: Path, destination: Path, manifest: ReleaseManifest
) -> None:
    """Copy exactly the manifest's files from `source` into a new `destination`.

    Every file is re-read without following links and must still match its
    manifest hash, so the copy is the validated content or the copy fails.
    Files and directories are fsynced where the platform allows it.
    """
    source_root = source.resolve()
    destination.mkdir(parents=True)
    directories = {destination}
    for relative, expected in manifest.files:
        origin = source_root / relative
        try:
            origin.parent.resolve().relative_to(source_root)
        except ValueError as error:
            raise WorkspaceViolation(
                f"{relative}: path escapes the workspace"
            ) from error
        data = _read_regular(origin, MAX_RELEASE_FILE_BYTES)
        if hashlib.sha256(data).hexdigest() != expected:
            raise WorkspaceViolation(f"{relative}: file changed after it was validated")
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        directories.add(target.parent)
    for directory in sorted(
        directories, key=lambda item: len(item.parts), reverse=True
    ):
        _fsync_directory(directory)


def _rename(source: Path, destination: Path) -> None:
    os.replace(source, destination)


class ExecutionBoundary(Protocol):
    def run(
        self, workspace: Path, commands: list[tuple[str, ...]], timeout: int
    ) -> dict[str, object]: ...


class RemoteExecutionBoundary:
    MAX_TRANSFER_BYTES: ClassVar[int] = 10_000_000

    def __init__(self, url: str, shared_root: Path) -> None:
        self.url = url.rstrip("/")
        self.shared_root = shared_root.resolve()

    def run(
        self, workspace: Path, commands: list[tuple[str, ...]], timeout: int
    ) -> dict[str, object]:
        resolved = workspace.resolve()
        try:
            resolved.relative_to(self.shared_root)
        except ValueError as error:
            raise WorkspaceViolation(
                "workspace is outside the shared execution root"
            ) from error
        safe_workspace = SafeWorkspace(resolved)
        manifest = safe_workspace.manifest()
        files: dict[str, str] = {}
        for relative, expected in manifest.files:
            data = _read_regular(resolved / relative, MAX_RELEASE_FILE_BYTES)
            if hashlib.sha256(data).hexdigest() != expected:
                raise WorkspaceViolation(f"{relative}: file changed during the check")
            files[relative] = data.decode("utf-8")
        if (
            sum(len(value.encode("utf-8")) for value in files.values())
            > self.MAX_TRANSFER_BYTES
        ):
            raise WorkspaceViolation("workspace exceeds isolated transfer limit")
        response = httpx.post(
            f"{self.url}/execute",
            json={
                "files": files,
                "commands": [list(command) for command in commands],
                "timeout": timeout,
            },
            timeout=timeout + 10,
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict) or "passed" not in result:
            raise WorkspaceViolation("execution boundary returned an invalid response")
        return result


class LocalExecutionBoundary:
    """Test/development boundary; production uses the isolated executor service."""

    SAFE_ENV: ClassVar[frozenset[str]] = frozenset(
        {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TMP", "TEMP"}
    )

    def __init__(
        self,
        execution_root: Path,
        *,
        frontend_modules: Path | None = None,
        python_executable: str | None = None,
    ) -> None:
        self.execution_root = execution_root.resolve()
        self.frontend_modules = frontend_modules
        self.python_executable = python_executable

    def run(
        self, workspace: Path, commands: list[tuple[str, ...]], timeout: int
    ) -> dict[str, object]:
        self.execution_root.mkdir(parents=True, exist_ok=True)
        execution = self.execution_root / uuid4().hex
        manifest = scan_release(workspace)
        outputs: list[str] = []
        exit_code = 0
        env = {
            name: value for name, value in os.environ.items() if name in self.SAFE_ENV
        }
        env.update(
            {
                "CI": "true",
                "HOME": str(execution),
                "NO_PROXY": "*",
                "HTTP_PROXY": "",
                "HTTPS_PROXY": "",
                "ALL_PROXY": "",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
        )
        try:
            materialize_manifest(workspace, execution, manifest)
            for original in commands:
                command = original
                cwd = execution / ("frontend" if original[0] == "npm" else "backend")
                if original[0] == "npm" and original[1] == "install":
                    if self.frontend_modules is None:
                        continue
                    shutil.copytree(
                        self.frontend_modules,
                        cwd / "node_modules",
                        symlinks=True,
                    )
                    continue
                if original[0] == "uv" and self.python_executable:
                    command = (self.python_executable, "-m", "pytest", "-q")
                completed = subprocess.run(
                    command,
                    cwd=cwd,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    shell=False,
                    check=False,
                    env=env,
                )
                outputs.extend((completed.stdout, completed.stderr))
                exit_code = completed.returncode
                if exit_code:
                    break
        except subprocess.TimeoutExpired as error:
            return {
                "passed": False,
                "exit_code": None,
                "output": f"isolated check timed out after {error.timeout} seconds",
            }
        finally:
            shutil.rmtree(execution, ignore_errors=True)
        return {
            "passed": exit_code == 0,
            "exit_code": exit_code,
            "output": "\n".join(outputs)[-12_000:],
        }

    def run_files(
        self,
        files: Mapping[str, str],
        commands: list[tuple[str, ...]],
        timeout: int,
    ) -> dict[str, object]:
        incoming = self.execution_root / f".incoming-{uuid4().hex}"
        workspace = SafeWorkspace(incoming)
        try:
            for relative, content in files.items():
                workspace.write(relative, content)
            return self.run(incoming, commands, timeout)
        finally:
            shutil.rmtree(incoming, ignore_errors=True)


def _transient_name(owner: str, purpose: str) -> str:
    """A hidden sibling name for a temporary copy, shorter than a UUID name.

    Temporary copies therefore never need longer paths than the directories
    they become (Windows limits directory paths to 248 characters).
    """
    return f".{owner[:8]}.{purpose}-{uuid4().hex[:8]}"


def _publication_paths(active: Path) -> tuple[Path, Path]:
    """The staging and backup siblings of an active workspace.

    The names are fixed per project (and shorter than the project's UUID), so
    a publication that crashed can be finished or rolled back by the next one;
    they are only used under the project's publication guard.
    """
    stem = active.name[:28]
    return active.with_name(f".{stem}.new"), active.with_name(f".{stem}.bak")


def _remove_tree(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def recover_publication(active: Path) -> None:
    """Finish or roll back a publication that stopped part-way (guard held).

    A leftover staging copy is discarded. A backup without an active workspace
    means the swap stopped between its two renames: the backup is restored. A
    backup next to an active workspace means the swap completed: it is removed.
    """
    staging, backup = _publication_paths(active)
    if staging.exists() or staging.is_symlink():
        _remove_tree(staging)
    if backup.exists():
        if active.exists():
            _remove_tree(backup)
        else:
            _rename(backup, active)
            _fsync_directory(active.parent)


def _active_manifest(active: Path) -> ReleaseManifest:
    if active.is_symlink() or (active.exists() and not active.is_dir()):
        raise ReleaseInventoryError(
            [(active.name, "the active workspace must be a directory")]
        )
    return scan_release(active) if active.is_dir() else EMPTY_MANIFEST


@dataclass
class RunWorkspace:
    """The private working copy of one run, stable across job attempts.

    A run builds in `projects/.runs/<project>/<run>`, a copy of exactly the
    released files of the project's active workspace taken when the run first
    starts; the fingerprint of that copy is the run's base (also persisted with
    the run). Retries and resumed
    runs reopen the same directory, so a run continued from its checkpoint sees
    the files its earlier tool calls wrote. Only `publish` changes the active
    workspace, and only while the active release is still the run's base;
    `rebase` explicitly moves the base to the current release.
    """

    active_root: Path
    run_root: Path
    workspace: SafeWorkspace

    @classmethod
    def open(
        cls,
        projects_root: Path,
        project_id: UUID,
        run_id: UUID,
        execution_boundary: ExecutionBoundary | None = None,
        guard: AbstractContextManager[None] | None = None,
    ) -> RunWorkspace:
        """Open the run's workspace, copying the active one on first use.

        `guard` (the project's publication lock) keeps the copy from observing
        a publication half-way.
        """
        projects = projects_root.resolve()
        active = projects / str(project_id)
        root = projects / ".runs" / str(project_id) / str(run_id)
        if not root.is_dir():
            staging = root.with_name(_transient_name(str(run_id), "staging"))
            staging.parent.mkdir(parents=True, exist_ok=True)
            try:
                with guard if guard is not None else nullcontext():
                    recover_publication(active)
                    base = _active_manifest(active)
                    materialize_manifest(active, staging, base)
                SafeWorkspace(staging).write_base_marker(base)
                staging.replace(root)
            except BaseException:
                shutil.rmtree(staging, ignore_errors=True)
                if not root.is_dir():
                    raise
        return cls(active, root, SafeWorkspace(root, execution_boundary))

    @property
    def base_fingerprint(self) -> str | None:
        """The fingerprint of the active release this run's files derive from."""
        return self.workspace.read_base_marker()

    def publish(
        self,
        guard: AbstractContextManager[None],
        *,
        expected_fingerprint: str | None = None,
        base_fingerprint: str | None = None,
    ) -> list[str]:
        """Replace the active workspace with exactly this run's validated files.

        Under `guard` (which serializes publications of the project), the run's
        files are inventoried again and must match `expected_fingerprint` (the
        approved release); exactly that manifest is copied to a staging
        sibling, re-hashed there, and fsynced; the active workspace is renamed
        to a backup and staging takes its place. The backup is removed only
        after the swap succeeded and restored when it failed. Internal evidence
        under `.agloom/` stays with the run.

        The active workspace must still be the run's base: `base_fingerprint`
        (the base persisted with the run) or, without it, the base recorded
        when the run's copy was taken. Raises `WorkspaceViolation` when the
        files differ from `expected_fingerprint` and `PublicationConflict` when
        another release replaced the base; neither changes the active
        workspace. Re-publishing a release that is already active is a no-op,
        so a retried publication never duplicates it.
        """
        active = self.active_root
        staging, backup = _publication_paths(active)
        with guard:
            manifest = self.workspace.manifest()
            if (
                expected_fingerprint is not None
                and manifest.fingerprint != expected_fingerprint
            ):
                raise WorkspaceViolation(
                    "the workspace changed after it was validated; nothing was published"
                )
            recover_publication(active)
            current = _active_manifest(active)
            if current.fingerprint != manifest.fingerprint:
                base = (
                    base_fingerprint
                    if base_fingerprint is not None
                    else self.workspace.read_base_marker()
                )
                if base is None or current.fingerprint != base:
                    raise PublicationConflict(
                        "another release replaced the project's workspace after "
                        "this run's base; nothing was published. Rebase the run "
                        "onto the current release, validate it again, and request "
                        "a new approval",
                        base=base,
                        current=current.fingerprint,
                    )
                self._swap(manifest, staging, backup)
            self.workspace.write_base_marker(manifest)
        return manifest.paths

    def rebase(self, guard: AbstractContextManager[None]) -> str:
        """Re-base the run onto the project's current active release.

        A three-way merge by content hash between the run's base, its files,
        and the active release: files only the active release changed (added,
        edited, or deleted) are taken from it; files only the run changed are
        kept. When both changed a file differently, `PublicationConflict`
        names the files and nothing changes. Returns the new base fingerprint;
        the rebased files form a new release that must be validated and
        approved again before it can be published.
        """
        active = self.active_root
        with guard:
            recover_publication(active)
            current = _active_manifest(active)
            base = self.workspace.read_base_manifest()
            if base is None:
                raise PublicationConflict(
                    "the run's base release is unknown; it cannot be rebased",
                    current=current.fingerprint,
                )
            if base.fingerprint == current.fingerprint:
                return current.fingerprint
            mine = dict(self.workspace.manifest().files)
            theirs = dict(current.files)
            original = dict(base.files)
            take: dict[str, str] = {}
            remove: list[str] = []
            conflicts: list[str] = []
            for path in sorted(original.keys() | mine.keys() | theirs.keys()):
                ours, other, was = mine.get(path), theirs.get(path), original.get(path)
                if ours == other or other == was:
                    continue
                if ours == was:
                    if other is None:
                        remove.append(path)
                    else:
                        take[path] = other
                else:
                    conflicts.append(path)
            if conflicts:
                raise PublicationConflict(
                    "the run and the current release changed the same files "
                    f"differently: {', '.join(conflicts[:20])}; nothing was rebased",
                    base=base.fingerprint,
                    current=current.fingerprint,
                    paths=tuple(conflicts),
                )
            contents: dict[str, str] = {}
            for path, expected in take.items():
                data = _read_regular(active / path, MAX_RELEASE_FILE_BYTES)
                if hashlib.sha256(data).hexdigest() != expected:
                    raise WorkspaceViolation(f"{path}: the active release changed")
                contents[path] = data.decode("utf-8")
            for path in remove:
                self.workspace.resolve(path).unlink()
            for path, text in contents.items():
                self.workspace.write(path, text)
            self.workspace.write_base_marker(current, rebased=True)
        return current.fingerprint

    def _swap(self, manifest: ReleaseManifest, staging: Path, backup: Path) -> None:
        active = self.active_root
        try:
            materialize_manifest(self.run_root, staging, manifest)
            staged = scan_release(
                staging,
                max_files=self.workspace.MAX_INVENTORY_FILES,
                max_bytes=self.workspace.MAX_TEXT_FILE_BYTES,
            )
            if staged != manifest:
                raise WorkspaceViolation(
                    "the staged release differs from the validated files; "
                    "nothing was published"
                )
            replaced = active.exists()
            if replaced:
                _rename(active, backup)
            installed = False
            try:
                _rename(staging, active)
                installed = True
                _fsync_directory(active.parent)
            except BaseException:
                if installed:
                    _rename(active, staging)
                if replaced:
                    _rename(backup, active)
                _fsync_directory(active.parent)
                raise
        finally:
            if staging.exists():
                _remove_tree(staging)
        if backup.exists():
            _remove_tree(backup)

    def discard(self) -> None:
        shutil.rmtree(self.run_root, ignore_errors=True)


class SafeWorkspace:
    MAX_INVENTORY_FILES: ClassVar[int] = MAX_RELEASE_FILES
    MAX_TEXT_FILE_BYTES: ClassVar[int] = MAX_RELEASE_FILE_BYTES
    FRONTEND_PACKAGES: ClassVar[frozenset[str]] = frozenset(
        {
            "react",
            "react-dom",
            "vite",
            "typescript",
            "@vitejs/plugin-react",
            "@types/react",
            "@types/react-dom",
            "vitest",
        }
    )
    FRONTEND_SCRIPTS: ClassVar[dict[str, str]] = {
        "build": "tsc && vite build",
        "test": "vitest run",
        "dev": "vite --host 0.0.0.0",
    }
    BACKEND_PACKAGES: ClassVar[frozenset[str]] = frozenset(
        {"fastapi", "httpx", "pydantic", "pytest", "pytest-asyncio"}
    )
    BACKEND_TEST: ClassVar[tuple[str, ...]] = (
        "uv",
        "run",
        "--no-project",
        "--with",
        "fastapi==0.116.1",
        "--with",
        "httpx==0.28.1",
        "--with",
        "pydantic==2.11.9",
        "--with",
        "pytest==8.4.2",
        "--with",
        "pytest-asyncio==1.2.0",
        "pytest",
        "-q",
    )
    CHECKS: ClassVar[frozenset[str]] = frozenset(
        {"frontend-build", "frontend-test", "backend-test"}
    )
    _SAFE_VERSION = re.compile(r"^[0-9A-Za-z.*+!<>=~^,_ -]+$")

    def _frontend_manifest(self) -> dict[str, object]:
        path = self.resolve("frontend/package.json")
        if not path.is_file():
            raise WorkspaceViolation("frontend/package.json is required")
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise WorkspaceViolation("frontend/package.json is invalid") from error
        if not isinstance(manifest, dict):
            raise WorkspaceViolation("frontend/package.json must be an object")
        forbidden_fields = {
            "optionalDependencies",
            "peerDependencies",
            "bundledDependencies",
            "bundleDependencies",
            "overrides",
            "resolutions",
            "workspaces",
        }
        present = forbidden_fields.intersection(manifest)
        if present:
            raise WorkspaceViolation(
                f"frontend package fields are not allowed: {sorted(present)}"
            )
        for section in ("dependencies", "devDependencies"):
            values = manifest.get(section, {})
            if not isinstance(values, dict):
                raise WorkspaceViolation(f"{section} must be an object")
            for name, version in values.items():
                if name not in self.FRONTEND_PACKAGES:
                    raise WorkspaceViolation(
                        f"frontend dependency is not allowlisted: {name}"
                    )
                if not isinstance(version, str) or not self._SAFE_VERSION.fullmatch(
                    version
                ):
                    raise WorkspaceViolation(
                        f"frontend dependency has an unsafe version: {name}"
                    )
        scripts = manifest.get("scripts", {})
        if not isinstance(scripts, dict):
            raise WorkspaceViolation("scripts must be an object")
        for name, command in scripts.items():
            if self.FRONTEND_SCRIPTS.get(name) != command:
                raise WorkspaceViolation(
                    f"frontend package script is not allowlisted: {name}"
                )
        return manifest

    def _validate_backend_manifest(self) -> None:
        path = self.resolve("backend/pyproject.toml")
        if not path.is_file():
            raise WorkspaceViolation("backend/pyproject.toml is required")
        try:
            manifest = tomllib.loads(path.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
            raise WorkspaceViolation("backend/pyproject.toml is invalid") from error
        if "build-system" in manifest:
            raise WorkspaceViolation("backend build-system is not allowed")
        project = manifest.get("project", {})
        if not isinstance(project, dict):
            raise WorkspaceViolation("backend project table is invalid")
        if project.get("scripts") or project.get("entry-points"):
            raise WorkspaceViolation("backend package scripts are not allowed")
        dependency_groups = manifest.get("dependency-groups", {})
        if dependency_groups and not isinstance(dependency_groups, dict):
            raise WorkspaceViolation("backend dependency-groups are invalid")
        project_dependencies = project.get("dependencies", [])
        if not isinstance(project_dependencies, list):
            raise WorkspaceViolation("backend dependencies must be a list")
        dependencies = list(project_dependencies)
        if isinstance(dependency_groups, dict):
            for values in dependency_groups.values():
                if not isinstance(values, list):
                    raise WorkspaceViolation("backend dependency group must be a list")
                dependencies.extend(values)
        optional = project.get("optional-dependencies", {})
        if optional:
            raise WorkspaceViolation("backend optional dependencies are not allowed")
        for dependency in dependencies:
            if not isinstance(dependency, str):
                raise WorkspaceViolation("backend dependency must be a string")
            match = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)", dependency)
            name = match.group(1).lower().replace("_", "-") if match else ""
            suffix = dependency[len(match.group(0)) :] if match else dependency
            if name not in self.BACKEND_PACKAGES:
                raise WorkspaceViolation(
                    f"backend dependency is not allowlisted: {name or dependency}"
                )
            if (
                not suffix
                or not self._SAFE_VERSION.fullmatch(suffix)
                or any(marker in dependency for marker in ("@", ";", "/", "\\", ":"))
            ):
                raise WorkspaceViolation(
                    f"backend dependency has an unsafe version: {dependency}"
                )

    def __init__(
        self, root: Path, execution_boundary: ExecutionBoundary | None = None
    ) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.execution_boundary = execution_boundary
        self._check_results: dict[tuple[str, str], dict[str, object]] = {}
        self._check_lock = threading.Lock()

    def resolve(self, relative: str) -> Path:
        """Map a validated relative path into the workspace.

        Links are never traversed: any existing component that is a symlink or
        junction is rejected, and the resolved path must stay inside the root.
        """
        normalized = normalize_relative_path(relative)
        current = self.root
        for part in normalized.split("/"):
            current = current / part
            if current.is_symlink() or current.is_junction():
                raise WorkspaceViolation("path traverses a symbolic link")
        candidate = current.resolve()
        try:
            candidate.relative_to(self.root)
        except ValueError as error:
            raise WorkspaceViolation("path escapes the project workspace") from error
        return candidate

    def read(self, relative: str, limit: int = 50_000) -> str:
        path = self.resolve(relative)
        if not path.is_file():
            raise FileNotFoundError(relative)
        try:
            data = _read_regular(path, self.MAX_TEXT_FILE_BYTES)
            text = data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise WorkspaceViolation("file is not valid UTF-8 text") from error
        return text[: max(limit, 1)]

    def write(self, relative: str, content: str) -> Path:
        """Write a release file atomically, without following links.

        Only release files are accepted: an allowed file type, UTF-8 text
        without NUL characters, within the size limit, outside internal
        evidence and generated directories. No existing component of the path
        may be a link or a non-directory, and the file is replaced by a rename,
        so a link planted at the target is replaced rather than followed.
        """
        normalized = normalize_relative_path(relative)
        parts = normalized.split("/")
        if _is_internal(parts):
            raise WorkspaceViolation(".agloom is reserved for internal evidence")
        generated = GENERATED_DIRECTORIES.intersection(parts[:-1])
        if generated:
            raise WorkspaceViolation(
                f"generated directories are not part of a release: {sorted(generated)}"
            )
        problem = release_file_problem(parts[-1])
        if problem is not None:
            raise WorkspaceViolation(f"{normalized}: {problem}")
        if not isinstance(content, str):
            raise WorkspaceViolation("content must be text")
        if "\0" in content:
            raise WorkspaceViolation(
                f"{normalized}: binary content (NUL characters) is not allowed"
            )
        try:
            data = content.encode("utf-8")
        except UnicodeEncodeError as error:
            raise WorkspaceViolation(
                f"{normalized}: content is not valid UTF-8 text"
            ) from error
        if len(data) > self.MAX_TEXT_FILE_BYTES:
            raise WorkspaceViolation(
                f"file exceeds the {self.MAX_TEXT_FILE_BYTES}-byte text limit"
            )
        path = self.resolve(normalized)
        if path.exists() and not path.is_file():
            raise WorkspaceViolation("path is not a regular file")
        parent = self._directory(parts[:-1])
        if os.path.normcase(path.parent) != os.path.normcase(parent):
            raise WorkspaceViolation("path escapes the project workspace")
        _replace_file(path, data)
        return path

    def _directory(self, parts: list[str]) -> Path:
        """Create the directories `parts` below the root, refusing links."""
        current = self.root
        for part in parts:
            current = current / part
            if current.is_symlink() or current.is_junction():
                raise WorkspaceViolation("path traverses a symbolic link")
            if current.exists() and not current.is_dir():
                raise WorkspaceViolation(f"{part} is a file, not a directory")
            current.mkdir(exist_ok=True)
            if current.is_symlink() or current.is_junction() or not current.is_dir():
                raise WorkspaceViolation("path traverses a symbolic link")
        resolved = current.resolve()
        try:
            resolved.relative_to(self.root)
        except ValueError as error:
            raise WorkspaceViolation("path escapes the project workspace") from error
        return resolved

    def write_playwright_evidence(self, payload: Mapping[str, Any]) -> Path:
        """Persist trusted browser evidence to the single internal marker."""
        required = {"navigation_succeeded", "url", "snapshot"}
        if set(payload) != required:
            raise WorkspaceViolation("Playwright evidence has an invalid shape")
        if (
            not isinstance(payload["navigation_succeeded"], bool)
            or not isinstance(payload["url"], str)
            or not isinstance(payload["snapshot"], str)
        ):
            raise WorkspaceViolation("Playwright evidence has invalid field types")
        return self._write_internal("playwright.json", dict(payload))

    def write_release_marker(self, payload: Mapping[str, Any]) -> Path:
        """Record the release this run published (trusted application code only)."""
        return self._write_internal("release.json", dict(payload))

    def read_release_marker(self) -> dict[str, Any] | None:
        return self._read_internal("release.json")

    def write_conflict_marker(self, payload: Mapping[str, Any]) -> Path:
        """Record the latest refused (stale) publication (trusted code only)."""
        return self._write_internal("conflict.json", dict(payload))

    def read_conflict_marker(self) -> dict[str, Any] | None:
        return self._read_internal("conflict.json")

    def _read_internal(self, name: str) -> dict[str, Any] | None:
        path = self.resolve(f"{INTERNAL_DIRECTORY}/{name}")
        if not path.is_file():
            return None
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return value if isinstance(value, dict) else None

    def _write_internal(self, name: str, payload: dict[str, Any]) -> Path:
        path = self.resolve(f"{INTERNAL_DIRECTORY}/{name}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return path

    def write_base_marker(
        self, base: ReleaseManifest, *, rebased: bool = False
    ) -> Path:
        """Record the active release this run's files derive from.

        `rebased` counts an explicit rebase; the count is part of the release
        approval key, so a rebased release always needs a new approval.
        """
        return self._write_internal(
            "base.json",
            {
                "fingerprint": base.fingerprint,
                "files": [list(item) for item in base.files],
                "rebases": self.rebase_count() + int(rebased),
            },
        )

    def rebase_count(self) -> int:
        value = self._read_base()
        count = value.get("rebases") if value is not None else None
        return count if isinstance(count, int) and count >= 0 else 0

    def _read_base(self) -> dict[str, Any] | None:
        return self._read_internal("base.json")

    def read_base_marker(self) -> str | None:
        value = self._read_base()
        fingerprint = value.get("fingerprint") if value is not None else None
        return fingerprint if isinstance(fingerprint, str) else None

    def read_base_manifest(self) -> ReleaseManifest | None:
        """The recorded base release, when its file list matches its fingerprint."""
        value = self._read_base()
        if value is None:
            return None
        files = value.get("files")
        if not isinstance(files, list) or not all(
            isinstance(item, list)
            and len(item) == 2
            and all(isinstance(part, str) for part in item)
            for item in files
        ):
            return None
        manifest = ReleaseManifest(tuple(sorted((path, sha) for path, sha in files)))
        if manifest.fingerprint != value.get("fingerprint"):
            return None
        return manifest

    def manifest(self) -> ReleaseManifest:
        """The exact release set: every file outside `.agloom/` with its hash.

        Raises `ReleaseInventoryError` naming each file that cannot be part of
        a release instead of leaving it out.
        """
        return scan_release(
            self.root,
            max_files=self.MAX_INVENTORY_FILES,
            max_bytes=self.MAX_TEXT_FILE_BYTES,
        )

    def fingerprint(self) -> str:
        """Digest of every release path and its content (see `ReleaseManifest`)."""
        return self.manifest().fingerprint

    def inventory(self) -> list[str]:
        return self.manifest().paths

    def run_check(self, name: str, timeout: int = 120) -> dict[str, object]:
        if name not in self.CHECKS:
            raise WorkspaceViolation(f"check is not allowlisted: {name}")
        cwd = self.root / ("frontend" if name.startswith("frontend") else "backend")
        if not cwd.is_dir():
            return {
                "passed": False,
                "exit_code": None,
                "output": f"missing {cwd.name}/",
            }
        commands: list[tuple[str, ...]]
        if name.startswith("frontend"):
            manifest = self._frontend_manifest()
            script = "build" if name == "frontend-build" else "test"
            if script not in manifest.get("scripts", {}):
                raise WorkspaceViolation(
                    f"frontend package script is required: {script}"
                )
            commands = [
                (
                    "npm",
                    "install",
                    "--ignore-scripts",
                    "--no-audit",
                    "--no-fund",
                    "--package-lock=false",
                ),
                ("npm", "run", script),
            ]
        else:
            self._validate_backend_manifest()
            commands = [self.BACKEND_TEST]
        if self.execution_boundary is None:
            raise WorkspaceViolation("an isolated execution boundary is required")
        fingerprint = self.fingerprint()
        key = (name, fingerprint)
        with self._check_lock:
            cached = self._check_results.get(key)
        if cached is not None:
            return dict(cached)
        result = self.execution_boundary.run(
            self.root, commands, min(max(timeout, 1), 300)
        )
        if self.fingerprint() != fingerprint:
            return {
                "passed": False,
                "exit_code": None,
                "output": "the workspace changed while the check ran; run it again",
            }
        with self._check_lock:
            self._check_results[key] = dict(result)
        return result
