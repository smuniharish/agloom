from __future__ import annotations

import json
import os
import threading
from contextlib import contextmanager
from uuid import UUID, uuid4

import pytest
from agloom import (
    DefaultLoopController,
    DefaultLoopEvaluator,
    LoopAction,
    LoopBudget,
    LoopObservation,
    LoopPolicy,
    LoopState,
)
from fastapi import HTTPException
from pydantic import ValidationError

from backend.product import safety, validation_executor
from backend.product.looping import ValidationLoopObserver
from backend.product.models import AcceptanceCriterion, LoopRun, RunProof
from backend.product.safety import (
    LocalExecutionBoundary,
    PublicationConflict,
    ReleaseInventoryError,
    RunWorkspace,
    SafeWorkspace,
    WorkspaceViolation,
)
from backend.product.store import MemoryStudioStore
from backend.product.validation import (
    ObjectiveValidator,
    release_is_current,
    validation_feedback,
)
from tests.product.conftest import TEST_PRINCIPAL
from tests.product.support import RecordingBoundary


def tracked_run(store: MemoryStudioStore) -> UUID:
    run = LoopRun(
        id=uuid4(),
        task_id=uuid4(),
        status="running",
        proof=RunProof(),
        created_at="2026-01-01T00:00:00Z",
    )
    store.runs[run.id] = run
    store.owners[run.id] = TEST_PRINCIPAL.tenant_id
    return run.id


def observer_for(
    workspace: SafeWorkspace,
    criteria: list[AcceptanceCriterion],
    store: MemoryStudioStore | None = None,
    **options,
) -> ValidationLoopObserver:
    studio = store or MemoryStudioStore()
    return ValidationLoopObserver(
        ObjectiveValidator(workspace),
        studio,
        tracked_run(studio),
        criteria,
        workspace,
        **options,
    )


def publish_marker(workspace: SafeWorkspace) -> None:
    workspace.write_release_marker({"fingerprint": workspace.fingerprint()})


def test_workspace_rejects_absolute_and_traversal_paths(tmp_path):
    workspace = SafeWorkspace(tmp_path / "workspace")
    with pytest.raises(WorkspaceViolation):
        workspace.resolve("../outside.txt")
    with pytest.raises(WorkspaceViolation):
        workspace.resolve(str((tmp_path / "absolute.txt").resolve()))
    with pytest.raises(WorkspaceViolation):
        workspace.run_check("rm-everything")


def _decide(observation):
    policy = LoopPolicy(max_iterations=3)
    budget = LoopBudget.from_policy(policy).model_copy(update={"iterations": 1})
    state = LoopState(loop_id="loop", objective="Build", budget=budget)
    evaluation = DefaultLoopEvaluator().evaluate(state, observation, policy)
    return DefaultLoopController().decide(
        state, observation, evaluation, policy, budget
    )


APP_CRITERION = AcceptanceCriterion(
    id="AC-1",
    description="React app exists",
    kind="file",
    target="frontend/src/App.tsx",
)


def test_validated_and_published_release_completes_the_loop(tmp_path):
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write("frontend/src/App.tsx", "export default function App() {}")
    store = MemoryStudioStore()
    observer = observer_for(workspace, [APP_CRITERION], store)
    publish_marker(workspace)

    observation = observer.observe(iteration=1, result={"messages": []})
    decision = _decide(observation)

    assert observation.validation_passed is True
    assert observation.objective_progress == 1
    assert observation.metadata["release_published"] is True
    assert decision.action is LoopAction.COMPLETE
    assert store.evidence_for_run(observer.run_id)[0].passed is True


def test_passing_criteria_without_a_release_keep_the_loop_going(tmp_path):
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write("frontend/src/App.tsx", "export default function App() {}")
    observer = observer_for(workspace, [APP_CRITERION])

    observation = observer.observe(iteration=1, result="built, not published")
    decision = _decide(observation)

    assert observation.validation_passed is False
    assert observation.objective_progress == 0.5
    assert observation.quality == 1
    assert decision.action is LoopAction.CONTINUE


def test_a_stale_release_does_not_complete_the_objective(tmp_path):
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write("frontend/src/App.tsx", "export default function App() {}")
    publish_marker(workspace)
    workspace.write(
        "frontend/src/App.tsx", "export default function App() { return 1 }"
    )

    assert release_is_current(workspace) is False
    assert (
        observer_for(workspace, [APP_CRITERION]).observe(iteration=1).validation_passed
        is False
    )


def test_incomplete_validation_continues_within_budget(tmp_path):
    criteria = [
        AcceptanceCriterion(
            id="AC-1",
            description="Backend exists",
            kind="file",
            target="backend/app.py",
        )
    ]
    observer = observer_for(SafeWorkspace(tmp_path / "workspace"), criteria)
    observation = observer.observe(iteration=1, result="work in progress")
    assert observation.validation_passed is False
    assert _decide(observation).action is LoopAction.CONTINUE


def test_manifest_policy_violation_becomes_repairable_loop_feedback(tmp_path):
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write(
        "frontend/package.json",
        json.dumps(
            {
                "scripts": {"build": "vite build"},
                "dependencies": {"react": "^19.1.1", "lucide-react": "latest"},
            }
        ),
    )
    criterion = AcceptanceCriterion(
        id="AC-1",
        description="Frontend production build succeeds",
        kind="command",
        target="frontend-build",
    )
    store = MemoryStudioStore()
    observer = observer_for(workspace, [criterion], store)

    observation = observer.observe(iteration=1, result="first attempt")
    feedback = validation_feedback(
        store.evidence_for_run(observer.run_id), released=False
    )

    assert observation.validation_passed is False
    assert observation.retryable is True
    assert feedback["failed_criteria"] == ["AC-1"]
    assert (
        feedback["results"][0]["details"]["error"]
        == "frontend dependency is not allowlisted: lucide-react"
    )


def test_playwright_marker_is_consumed_as_objective_evidence(tmp_path):
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write_playwright_evidence(
        {
            "navigation_succeeded": True,
            "url": "http://target-preview",
            "snapshot": "Product preview ready",
        }
    )
    criterion = AcceptanceCriterion(
        id="AC-4",
        description="Preview is browser validated",
        kind="browser",
        target="http://target-preview",
        expected="Product preview ready",
    )
    result = ObjectiveValidator(workspace).validate([criterion])[0]
    assert result.source == "playwright"
    assert result.passed is True


@pytest.mark.parametrize(
    "payload",
    [
        {
            "navigation_succeeded": True,
            "url": "http://attacker.invalid",
            "snapshot": "Product preview ready",
        },
        {
            "navigation_succeeded": True,
            "url": "http://target-preview",
            "snapshot": "Wrong page",
        },
        {
            "navigation_succeeded": False,
            "url": "http://target-preview",
            "snapshot": "Product preview ready",
        },
    ],
)
def test_browser_validation_rejects_wrong_url_content_or_navigation(tmp_path, payload):
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write_playwright_evidence(payload)
    criterion = AcceptanceCriterion(
        id="AC-4",
        description="Preview is browser validated",
        kind="browser",
        target="http://target-preview",
        expected="Product preview ready",
    )
    assert ObjectiveValidator(workspace).validate([criterion])[0].passed is False


def test_feedback_reports_the_latest_iteration_and_the_release_step(tmp_path):
    criterion = AcceptanceCriterion(
        id="AC-1",
        description="Backend exists",
        kind="file",
        target="backend/app.py",
    )
    workspace = SafeWorkspace(tmp_path / "workspace")
    store = MemoryStudioStore()
    observer = observer_for(workspace, [criterion], store)
    assert (
        validation_feedback([], released=False)["instruction"]
        == "No validation has run yet."
    )

    observer.observe(iteration=1, result="first attempt")
    first = validation_feedback(store.evidence_for_run(observer.run_id), released=False)
    workspace.write("backend/app.py", "app = None")
    observer.observe(iteration=2, result="second attempt")
    second = validation_feedback(
        store.evidence_for_run(observer.run_id), released=False
    )
    published = validation_feedback(
        store.evidence_for_run(observer.run_id), released=True
    )

    assert (first["iteration"], first["failed_criteria"]) == (1, ["AC-1"])
    assert first["results"][0]["passed"] is False
    assert (second["iteration"], second["failed_criteria"]) == (2, [])
    assert "publish_release" in second["instruction"]
    assert (
        published["instruction"] == "All criteria passed and the release is published."
    )


def test_resumed_iterations_overwrite_rather_than_duplicate_evidence(tmp_path):
    workspace = SafeWorkspace(tmp_path / "workspace")
    store = MemoryStudioStore()
    observer = observer_for(workspace, [APP_CRITERION], store)
    observer.observe(iteration=1, result="interrupted")
    workspace.write("frontend/src/App.tsx", "export default function App() {}")
    observer.observe(iteration=1, result="replayed")

    [evidence] = store.evidence_for_run(observer.run_id)
    assert evidence.passed is True


def test_observer_streams_deterministic_criterion_progress(tmp_path):
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write("frontend/src/App.tsx", "export default function App() {}")
    events = []
    criteria = [
        APP_CRITERION,
        AcceptanceCriterion(
            id="AC-2",
            description="Backend exists",
            kind="file",
            target="backend/app.py",
        ),
    ]
    observer = observer_for(workspace, criteria, on_iteration=events.append)

    observer.observe(iteration=2, result="partial implementation")

    assert events == [
        {
            "iteration": 2,
            "progress": 1 / 3,
            "quality": 0.5,
            "passed_criteria": 1,
            "acceptance_criteria": 2,
            "failed_criteria": ["AC-2"],
            "release_published": False,
            "message": "1 of 2 acceptance criteria passed.",
        }
    ]


def test_failed_iteration_keeps_evidence_without_claiming_loop_progress(tmp_path):
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write("frontend/src/App.tsx", "export default function App() {}")
    store = MemoryStudioStore()
    observer = observer_for(workspace, [APP_CRITERION], store)

    observation = observer.observe(iteration=1, error=OSError("workspace write failed"))

    [evidence] = store.evidence_for_run(observer.run_id)
    assert evidence.passed
    # The loop runner validates observations; a progress claim would mask the error.
    assert LoopObservation.model_validate(observation.model_dump()) is not None
    assert observation.error_type == "OSError"
    assert observation.objective_progress is None
    assert observation.objective_complete is None
    assert observation.validation_passed is None
    assert observation.quality is None
    assert observation.metadata["passed_criteria"] == 1
    decision = _decide(observation)
    assert decision.action is LoopAction.FAIL
    assert "OSError" in decision.reason


def test_allowed_frontend_installs_without_scripts_then_builds(tmp_path, monkeypatch):
    calls = []

    class Boundary:
        def run(self, root, commands, timeout):
            calls.append((root, commands, timeout))
            return {"passed": True, "exit_code": 0, "output": "ok"}

    workspace = SafeWorkspace(tmp_path / "workspace", Boundary())
    workspace.write(
        "frontend/package.json",
        json.dumps(
            {
                "scripts": {"build": "tsc && vite build"},
                "dependencies": {"react": "^19.1.1", "react-dom": "^19.1.1"},
                "devDependencies": {"typescript": "^5.9.2", "vite": "^7.1.7"},
            }
        ),
    )
    result = workspace.run_check("frontend-build")
    assert result["passed"] is True
    assert calls[0][1][0] == (
        "npm",
        "install",
        "--ignore-scripts",
        "--no-audit",
        "--no-fund",
        "--package-lock=false",
    )
    assert calls[0][1][1] == ("npm", "run", "build")


@pytest.mark.parametrize(
    ("manifest", "message"),
    [
        (
            {
                "scripts": {"build": "tsc && vite build"},
                "dependencies": {"left-pad": "1.3.0"},
            },
            "dependency is not allowlisted",
        ),
        (
            {
                "scripts": {
                    "build": "tsc && vite build",
                    "postinstall": "node steal.js",
                },
                "dependencies": {"react": "^19.1.1"},
            },
            "package script is not allowlisted",
        ),
        (
            {
                "scripts": {"build": "node steal.js"},
                "dependencies": {"react": "^19.1.1"},
            },
            "package script is not allowlisted",
        ),
        (
            {
                "scripts": {"build": "tsc && vite build"},
                "dependencies": {"react": "^19.1.1"},
                "optionalDependencies": {"left-pad": "1.3.0"},
            },
            "package fields are not allowed",
        ),
    ],
)
def test_frontend_rejects_untrusted_dependencies_and_scripts(
    tmp_path, manifest, message
):
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write("frontend/package.json", json.dumps(manifest))
    with pytest.raises(WorkspaceViolation, match=message):
        workspace.run_check("frontend-build")


def test_allowed_backend_uses_fixed_no_project_environment(tmp_path, monkeypatch):
    calls = []

    class Boundary:
        def run(self, root, commands, timeout):
            calls.append((root, commands, timeout))
            return {"passed": True, "exit_code": 0, "output": "9 passed"}

    workspace = SafeWorkspace(tmp_path / "workspace", Boundary())
    workspace.write(
        "backend/pyproject.toml",
        """
[project]
name = "generated-api"
version = "0.1.0"
dependencies = ["fastapi>=0.116,<1", "pydantic>=2,<3"]

[dependency-groups]
dev = ["pytest>=8,<10", "pytest-asyncio>=1,<2"]
""".strip(),
    )
    result = workspace.run_check("backend-test")
    assert result["passed"] is True
    assert calls[0][1] == [SafeWorkspace.BACKEND_TEST]
    assert "--no-project" in calls[0][1][0]


def test_check_requires_an_execution_boundary(tmp_path):
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write(
        "frontend/package.json",
        json.dumps(
            {
                "scripts": {"build": "tsc && vite build"},
                "dependencies": {"react": "19.1.1"},
            }
        ),
    )
    with pytest.raises(WorkspaceViolation, match="isolated execution boundary"):
        workspace.run_check("frontend-build")


def test_local_boundary_uses_disposable_copy_and_scrubs_credentials(
    tmp_path, monkeypatch
):
    workspace = tmp_path / "attempt"
    (workspace / "backend").mkdir(parents=True)
    (workspace / "backend" / "test_app.py").write_text("def test_ok(): pass")
    observed = {}

    def run(command, **kwargs):
        observed.update(kwargs)
        observed["command"] = command
        assert kwargs["cwd"] != workspace / "backend"
        assert (kwargs["cwd"] / "test_app.py").is_file()
        assert "DATABASE_URL" not in kwargs["env"]
        assert "EXPLABS_API_KEY" not in kwargs["env"]

        class Result:
            returncode = 0
            stdout = "passed"
            stderr = ""

        return Result()

    monkeypatch.setenv("DATABASE_URL", "secret")
    monkeypatch.setenv("EXPLABS_API_KEY", "secret")
    monkeypatch.setattr("subprocess.run", run)
    boundary = LocalExecutionBoundary(
        tmp_path / "executions", python_executable="python"
    )
    assert boundary.run(workspace, [SafeWorkspace.BACKEND_TEST], 10)["passed"]
    assert list((tmp_path / "executions").iterdir()) == []


@pytest.mark.skipif(os.name != "posix", reason="npm executable links require POSIX")
def test_preinstalled_frontend_executables_keep_relative_symlinks(
    tmp_path, monkeypatch
):
    modules = tmp_path / "trusted-modules"
    binary = modules / ".bin"
    library = modules / "typescript" / "bin"
    binary.mkdir(parents=True)
    library.mkdir(parents=True)
    (library / "tsc").write_text("trusted")
    (binary / "tsc").symlink_to("../typescript/bin/tsc")

    def run(command, **kwargs):
        executable = kwargs["cwd"] / "node_modules" / ".bin" / "tsc"
        assert executable.is_symlink()
        assert executable.resolve().read_text() == "trusted"

        class Result:
            returncode = 0
            stdout = "passed"
            stderr = ""

        return Result()

    monkeypatch.setattr("subprocess.run", run)
    boundary = LocalExecutionBoundary(tmp_path / "runs", frontend_modules=modules)
    result = boundary.run_files(
        {"frontend/package.json": "{}"},
        [validation_executor.FRONTEND_INSTALL, ("npm", "run", "build")],
        10,
    )
    assert result["passed"] is True
    assert list((tmp_path / "runs").iterdir()) == []


def test_run_workspace_is_reused_by_later_attempts(tmp_path):
    projects = tmp_path / "projects"
    project_id, run_id = uuid4(), uuid4()
    SafeWorkspace(projects / str(project_id)).write("app.txt", "active")
    first = RunWorkspace.open(projects, project_id, run_id)
    first.workspace.write("app.txt", "in progress")
    second = RunWorkspace.open(projects, project_id, run_id)

    assert second.run_root == first.run_root
    assert second.workspace.read("app.txt") == "in progress"
    assert SafeWorkspace(projects / str(project_id)).read("app.txt") == "active"


def test_publication_is_guarded_atomic_and_excludes_internal_evidence(tmp_path):
    projects = tmp_path / "projects"
    project_id = uuid4()
    active = projects / str(project_id)
    SafeWorkspace(active).write("app.txt", "active")
    attempt = RunWorkspace.open(projects, project_id, uuid4())
    attempt.workspace.write("app.txt", "release")
    attempt.workspace.write_release_marker({"fingerprint": "x"})

    @contextmanager
    def rejected_guard():
        raise RuntimeError("publication refused")
        yield

    with pytest.raises(RuntimeError, match="publication refused"):
        attempt.publish(rejected_guard())
    assert SafeWorkspace(active).read("app.txt") == "active"

    @contextmanager
    def accepted_guard():
        yield

    files = attempt.publish(accepted_guard())
    assert files == ["app.txt"]
    assert SafeWorkspace(active).read("app.txt") == "release"
    assert not (active / ".agloom").exists()
    assert attempt.workspace.read("app.txt") == "release"
    assert sorted(path.name for path in projects.iterdir()) == [
        ".runs",
        str(project_id),
    ]


def test_temporary_copies_are_shorter_than_their_final_directories(
    tmp_path, monkeypatch
):
    # Windows limits directory paths to 248 characters; temporary copies must
    # never be the first place a deep workspace path hits that limit.
    destinations: list[str] = []
    materialize = safety.materialize_manifest

    def recording_materialize(source, destination, manifest):
        destinations.append(os.path.basename(os.fspath(destination)))
        return materialize(source, destination, manifest)

    monkeypatch.setattr(safety, "materialize_manifest", recording_materialize)
    projects = tmp_path / "projects"
    project_id, run_id = uuid4(), uuid4()
    SafeWorkspace(projects / str(project_id)).write("app.txt", "active")
    attempt = RunWorkspace.open(projects, project_id, run_id)
    attempt.workspace.write("app.txt", "release")

    @contextmanager
    def accepted_guard():
        yield

    attempt.publish(accepted_guard())

    assert len(destinations) == 2
    for name in destinations:
        assert name.startswith(".")
        assert len(name) < len(str(run_id))
    assert SafeWorkspace(projects / str(project_id)).read("app.txt") == "release"
    attempt.discard()
    assert not attempt.run_root.exists()


@contextmanager
def _unguarded():
    yield


def _project_with_run(tmp_path, files: dict[str, str]):
    projects = tmp_path / "projects"
    project_id = uuid4()
    active = SafeWorkspace(projects / str(project_id))
    for relative, content in files.items():
        active.write(relative, content)
    return projects, project_id, active


def _snapshot(root) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_failure_mid_copy_leaves_the_previous_release_intact(tmp_path, monkeypatch):
    projects, project_id, active = _project_with_run(
        tmp_path, {"a.txt": "v1", "b.txt": "v1"}
    )
    before = _snapshot(active.root)
    attempt = RunWorkspace.open(projects, project_id, uuid4())
    attempt.workspace.write("a.txt", "v2")
    attempt.workspace.write("c.txt", "v2")
    real_read = safety._read_regular
    real_materialize = safety.materialize_manifest
    copied: list[object] = []

    def failing_read(path, limit):
        if copied:
            copied.append(path)
            if len(copied) == 3:
                raise OSError("disk failed mid-copy")
        return real_read(path, limit)

    def copying(source, destination, manifest):
        copied.append(destination)
        return real_materialize(source, destination, manifest)

    monkeypatch.setattr(safety, "_read_regular", failing_read)
    monkeypatch.setattr(safety, "materialize_manifest", copying)
    with pytest.raises(OSError, match="mid-copy"):
        attempt.publish(_unguarded())

    assert _snapshot(active.root) == before
    assert sorted(path.name for path in projects.iterdir()) == [
        ".runs",
        str(project_id),
    ]


def test_failure_during_the_swap_restores_the_previous_release(tmp_path, monkeypatch):
    projects, project_id, active = _project_with_run(tmp_path, {"a.txt": "v1"})
    attempt = RunWorkspace.open(projects, project_id, uuid4())
    attempt.workspace.write("a.txt", "v2")
    real_rename = safety._rename

    def failing_rename(source, destination):
        if source.name.endswith(".new"):
            raise OSError("rename failed")
        real_rename(source, destination)

    monkeypatch.setattr(safety, "_rename", failing_rename)
    with pytest.raises(OSError, match="rename failed"):
        attempt.publish(_unguarded())

    assert active.read("a.txt") == "v1"
    assert sorted(path.name for path in projects.iterdir()) == [
        ".runs",
        str(project_id),
    ]


def test_failure_syncing_the_swap_restores_the_previous_release(tmp_path, monkeypatch):
    projects, project_id, active = _project_with_run(tmp_path, {"a.txt": "v1"})
    attempt = RunWorkspace.open(projects, project_id, uuid4())
    attempt.workspace.write("a.txt", "v2")
    sync_directory = safety._fsync_directory
    failed = False

    def fail_commit(path):
        nonlocal failed
        if path == active.root.parent and not failed:
            failed = True
            assert active.read("a.txt") == "v2"
            raise OSError("could not sync the release")
        sync_directory(path)

    monkeypatch.setattr(safety, "_fsync_directory", fail_commit)
    with pytest.raises(OSError, match="could not sync the release"):
        attempt.publish(_unguarded())

    assert active.read("a.txt") == "v1"
    assert attempt.workspace.read("a.txt") == "v2"
    assert sorted(path.name for path in projects.iterdir()) == [
        ".runs",
        str(project_id),
    ]
    attempt.publish(_unguarded())
    assert active.read("a.txt") == "v2"


def test_a_publication_interrupted_between_renames_is_recovered(tmp_path):
    projects, project_id, active = _project_with_run(tmp_path, {"a.txt": "v1"})
    staging, backup = safety._publication_paths(active.root)
    # A crash after the active workspace moved to the backup and while a
    # half-written staging copy existed.
    active.root.rename(backup)
    staging.mkdir()
    (staging / "partial.txt").write_text("partial")

    attempt = RunWorkspace.open(projects, project_id, uuid4())
    assert attempt.workspace.read("a.txt") == "v1"
    assert active.read("a.txt") == "v1"
    assert not staging.exists()
    assert not backup.exists()

    # A crash after the swap but before the backup was removed.
    attempt.workspace.write("a.txt", "v2")
    attempt.publish(_unguarded())
    backup.mkdir()
    (backup / "a.txt").write_text("v1")
    later = RunWorkspace.open(projects, project_id, uuid4())
    assert later.workspace.read("a.txt") == "v2"
    assert not backup.exists()


def test_concurrent_publications_from_the_same_base_cannot_interleave(tmp_path):
    projects, project_id, active = _project_with_run(tmp_path, {"shared.txt": "v1"})
    store = MemoryStudioStore()
    first = RunWorkspace.open(projects, project_id, uuid4())
    second = RunWorkspace.open(projects, project_id, uuid4())
    first.workspace.write("shared.txt", "first")
    first.workspace.write("first.txt", "first")
    second.workspace.write("shared.txt", "second")
    second.workspace.write("second.txt", "second")
    barrier = threading.Barrier(2)
    outcomes: dict[str, object] = {}

    def publish(name: str, attempt: RunWorkspace) -> None:
        barrier.wait()
        try:
            outcomes[name] = attempt.publish(store.publication_lock(project_id))
        except PublicationConflict as error:
            outcomes[name] = error

    threads = [
        threading.Thread(target=publish, args=("first", first)),
        threading.Thread(target=publish, args=("second", second)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    winners = [name for name, value in outcomes.items() if isinstance(value, list)]
    losers = [
        name
        for name, value in outcomes.items()
        if isinstance(value, PublicationConflict)
    ]
    assert len(winners) == 1
    assert len(losers) == 1
    winner = first if winners == ["first"] else second
    assert active.manifest() == winner.workspace.manifest()
    assert active.inventory() == sorted(["shared.txt", f"{winners[0]}.txt"])


def test_republishing_the_active_release_is_idempotent(tmp_path, monkeypatch):
    projects, project_id, active = _project_with_run(tmp_path, {"a.txt": "v1"})
    attempt = RunWorkspace.open(projects, project_id, uuid4())
    attempt.workspace.write("a.txt", "v2")
    assert attempt.publish(_unguarded()) == ["a.txt"]

    swaps: list[object] = []
    monkeypatch.setattr(safety, "_rename", lambda *args: swaps.append(args))
    assert attempt.publish(_unguarded()) == ["a.txt"]
    assert swaps == []
    assert active.read("a.txt") == "v2"


def test_publication_refuses_files_that_differ_from_the_validated_set(tmp_path):
    projects, project_id, active = _project_with_run(tmp_path, {"a.txt": "v1"})
    attempt = RunWorkspace.open(projects, project_id, uuid4())
    attempt.workspace.write("a.txt", "validated")
    validated = attempt.workspace.fingerprint()
    attempt.workspace.write("a.txt", "changed after validation")

    with pytest.raises(WorkspaceViolation, match="changed after it was validated"):
        attempt.publish(_unguarded(), expected_fingerprint=validated)
    assert active.read("a.txt") == "v1"


def test_published_set_is_exactly_the_validated_set_including_deletions(tmp_path):
    projects, project_id, active = _project_with_run(
        tmp_path, {"keep.txt": "keep", "gone.txt": "gone", ".gitignore": "dist/\n"}
    )
    attempt = RunWorkspace.open(projects, project_id, uuid4())
    before = attempt.workspace.fingerprint()
    attempt.workspace.resolve("gone.txt").unlink()
    assert attempt.workspace.fingerprint() != before

    files = attempt.publish(
        _unguarded(), expected_fingerprint=attempt.workspace.fingerprint()
    )
    assert files == [".gitignore", "keep.txt"]
    assert set(_snapshot(active.root)) == {".gitignore", "keep.txt"}
    assert active.manifest() == attempt.workspace.manifest()


@pytest.mark.parametrize(
    ("relative", "content", "message"),
    [
        ("frontend/logo.png", "image", "file type '.png' is not allowed"),
        ("tool.exe", "binary", "file type '.exe' is not allowed"),
        ("Makefile", "all:", "file type 'Makefile' is not allowed"),
        ("app.py", "print(1)\0", "binary content"),
        ("app.py", "\ud800", "not valid UTF-8"),
        ("app.py", "x" * 13, "12-byte text limit"),
        ("frontend/dist/app.js", "built", "generated directories"),
        ("app.py/inner.py", "x", "app.py is a file"),
    ],
)
def test_writes_accept_only_bounded_utf8_release_files(
    tmp_path, monkeypatch, relative, content, message
):
    monkeypatch.setattr(SafeWorkspace, "MAX_TEXT_FILE_BYTES", 12)
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write("app.py", "print(0)")
    with pytest.raises(WorkspaceViolation, match=message):
        workspace.write(relative, content)
    assert workspace.inventory() == ["app.py"]
    assert workspace.read("app.py") == "print(0)"
    # Every file type the reference app produces stays writable.
    for name in ("App.tsx", "main.ts", "index.html", "a.css", "pyproject.toml"):
        workspace.write(name, "x")
    workspace.write(".gitignore", "dist/")
    assert not list(workspace.root.glob(".*.partial"))


def test_writes_replace_a_planted_link_instead_of_following_it(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write("app.txt", "app")
    target = workspace.root / "notes.txt"
    try:
        os.symlink(outside, target)
    except OSError:
        if os.name != "nt":
            raise
        # Unprivileged Windows accounts cannot create symlinks; a hard link is
        # the file alias they can plant.
        os.link(outside, target)

    if target.is_symlink():
        with pytest.raises(WorkspaceViolation, match="symbolic link"):
            workspace.write("notes.txt", "overwritten")
    else:
        workspace.write("notes.txt", "overwritten")
        assert target.read_text() == "overwritten"
    assert outside.read_text() == "secret"


@pytest.mark.parametrize(
    ("relative", "content", "problem"),
    [
        ("data.bin", b"payload", "file type '.bin' is not allowed"),
        ("notes.txt", b"text\0nul", "binary"),
        ("big.txt", b"x" * 13, "exceeds"),
    ],
)
def test_files_the_release_cannot_contain_block_publication(
    tmp_path, monkeypatch, relative, content, problem
):
    monkeypatch.setattr(SafeWorkspace, "MAX_TEXT_FILE_BYTES", 12)
    projects, project_id, active = _project_with_run(tmp_path, {"a.txt": "v1"})
    before = _snapshot(active.root)
    attempt = RunWorkspace.open(projects, project_id, uuid4())
    attempt.workspace.write("a.txt", "v2")
    # Planted next to the release, e.g. by a check or a stray process.
    (attempt.run_root / relative).write_bytes(content)

    with pytest.raises(ReleaseInventoryError, match=problem):
        attempt.publish(_unguarded())
    assert _snapshot(active.root) == before


def test_files_created_after_approval_are_never_published(tmp_path):
    projects, project_id, active = _project_with_run(tmp_path, {"a.txt": "v1"})
    attempt = RunWorkspace.open(projects, project_id, uuid4())
    attempt.workspace.write("a.txt", "v2")
    approved = attempt.workspace.fingerprint()
    attempt.workspace.write("late.txt", "added after approval")

    with pytest.raises(WorkspaceViolation, match="changed after it was validated"):
        attempt.publish(_unguarded(), expected_fingerprint=approved)
    assert active.inventory() == ["a.txt"]
    assert active.read("a.txt") == "v1"


def test_published_files_hash_to_the_approved_fingerprint(tmp_path):
    projects, project_id, active = _project_with_run(tmp_path, {"a.txt": "v1"})
    attempt = RunWorkspace.open(projects, project_id, uuid4())
    attempt.workspace.write("src/app.py", "print('release')")
    attempt.workspace.write_playwright_evidence(
        {"navigation_succeeded": True, "url": "u", "snapshot": "s"}
    )
    approved = attempt.workspace.fingerprint()

    attempt.publish(_unguarded(), expected_fingerprint=approved)
    assert active.fingerprint() == approved
    assert active.manifest() == attempt.workspace.manifest()
    assert set(_snapshot(active.root)) == {"a.txt", "src/app.py"}


def test_a_staged_copy_that_differs_from_the_manifest_is_not_activated(
    tmp_path, monkeypatch
):
    projects, project_id, active = _project_with_run(tmp_path, {"a.txt": "v1"})
    before = _snapshot(active.root)
    attempt = RunWorkspace.open(projects, project_id, uuid4())
    attempt.workspace.write("a.txt", "v2")
    materialize = safety.materialize_manifest

    def tampering(source, destination, manifest):
        materialize(source, destination, manifest)
        if destination.name.endswith(".new"):
            (destination / "a.txt").write_text("tampered")

    monkeypatch.setattr(safety, "materialize_manifest", tampering)
    with pytest.raises(WorkspaceViolation, match="staged release differs"):
        attempt.publish(_unguarded())
    assert _snapshot(active.root) == before
    assert sorted(path.name for path in projects.iterdir()) == [
        ".runs",
        str(project_id),
    ]


def test_a_run_built_on_a_replaced_release_is_refused_until_rebased(tmp_path):
    projects, project_id, active = _project_with_run(
        tmp_path, {"shared.txt": "v1", "theirs.txt": "v1", "gone.txt": "v1"}
    )
    first = RunWorkspace.open(projects, project_id, uuid4())
    second = RunWorkspace.open(projects, project_id, uuid4())
    base = first.base_fingerprint
    assert base == second.base_fingerprint == active.fingerprint()
    first.workspace.write("theirs.txt", "first")
    first.workspace.resolve("gone.txt").unlink()
    first.workspace.write("first.txt", "first")
    first.publish(_unguarded())
    published = active.manifest()
    second.workspace.write("shared.txt", "second")

    with pytest.raises(PublicationConflict) as stale:
        second.publish(
            _unguarded(), expected_fingerprint=second.workspace.fingerprint()
        )
    assert stale.value.base == base
    assert stale.value.current == published.fingerprint
    assert active.manifest() == published

    rebased = second.rebase(_unguarded())
    assert rebased == published.fingerprint == second.base_fingerprint
    assert second.workspace.rebase_count() == 1
    assert second.workspace.inventory() == ["first.txt", "shared.txt", "theirs.txt"]
    assert second.workspace.read("theirs.txt") == "first"
    assert second.workspace.read("shared.txt") == "second"
    second.publish(_unguarded(), expected_fingerprint=second.workspace.fingerprint())
    assert active.manifest() == second.workspace.manifest()


def test_a_rebase_refuses_files_both_releases_changed(tmp_path):
    projects, project_id, active = _project_with_run(tmp_path, {"shared.txt": "v1"})
    first = RunWorkspace.open(projects, project_id, uuid4())
    second = RunWorkspace.open(projects, project_id, uuid4())
    first.workspace.write("shared.txt", "first")
    first.publish(_unguarded())
    second.workspace.write("shared.txt", "second")
    before = second.workspace.manifest()
    base = second.base_fingerprint

    with pytest.raises(PublicationConflict) as conflict:
        second.rebase(_unguarded())
    assert conflict.value.paths == ("shared.txt",)
    assert second.workspace.manifest() == before
    assert second.base_fingerprint == base
    with pytest.raises(PublicationConflict):
        second.publish(_unguarded())
    assert active.read("shared.txt") == "first"


def test_the_persisted_base_decides_whether_a_release_is_stale(tmp_path):
    projects, project_id, active = _project_with_run(tmp_path, {"a.txt": "v1"})
    attempt = RunWorkspace.open(projects, project_id, uuid4())
    attempt.workspace.write("a.txt", "v2")

    with pytest.raises(PublicationConflict):
        attempt.publish(_unguarded(), base_fingerprint="0" * 64)
    assert active.read("a.txt") == "v1"

    # Without any record of the base, the publication fails closed.
    attempt.workspace.resolve(".agloom/base.json").unlink()
    assert attempt.base_fingerprint is None
    with pytest.raises(PublicationConflict):
        attempt.publish(_unguarded())
    assert active.read("a.txt") == "v1"
    attempt.publish(_unguarded(), base_fingerprint=active.fingerprint())
    assert active.read("a.txt") == "v2"


@pytest.mark.parametrize(
    ("relative", "content"),
    [
        ("frontend/dist/index.js", b"compiled"),
        ("backend/.venv/site.py", b"dependency"),
        ("backend/__pycache__/cached.py", b"cache"),
        ("frontend/node_modules/react/index.js", b"module"),
        ("frontend/logo.png", b"\x89PNG\xff binary"),
        ("bad.txt", b"\xff\xfe\x00"),
    ],
)
def test_release_inventory_names_files_it_cannot_release(tmp_path, relative, content):
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write("frontend/src/App.tsx", "export default function App() {}")
    path = workspace.root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)

    with pytest.raises(ReleaseInventoryError) as raised:
        workspace.fingerprint()
    assert relative.split("/")[0] in str(raised.value)
    assert any(relative.startswith(path) for path, _ in raised.value.problems)
    with pytest.raises(ReleaseInventoryError):
        workspace.inventory()


def test_release_inventory_enforces_file_size_and_count_bounds(tmp_path, monkeypatch):
    monkeypatch.setattr(SafeWorkspace, "MAX_INVENTORY_FILES", 2)
    monkeypatch.setattr(SafeWorkspace, "MAX_TEXT_FILE_BYTES", 12)
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write("a.txt", "small")
    workspace.write("b.py", "print('b')")
    assert workspace.inventory() == ["a.txt", "b.py"]
    with pytest.raises(WorkspaceViolation, match="12-byte text limit"):
        workspace.write("large.txt", "x" * 13)
    (workspace.root / "large.txt").write_text("x" * 13)
    with pytest.raises(ReleaseInventoryError, match=r"large\.txt: file exceeds"):
        workspace.inventory()
    with pytest.raises(WorkspaceViolation, match="text limit"):
        workspace.read("large.txt")
    (workspace.root / "large.txt").unlink()
    workspace.write("c.md", "third")
    with pytest.raises(ReleaseInventoryError, match="the limit is 2"):
        workspace.inventory()


def test_inventory_over_the_limit_blocks_fingerprint_and_publication(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(SafeWorkspace, "MAX_INVENTORY_FILES", 3)
    projects, project_id, active = _project_with_run(
        tmp_path, {"a.txt": "v1", "b.txt": "v1"}
    )
    before = _snapshot(active.root)
    attempt = RunWorkspace.open(projects, project_id, uuid4())
    attempt.workspace.write("c.txt", "v1")
    at_limit = attempt.workspace.fingerprint()
    assert attempt.workspace.fingerprint() == at_limit
    assert len(attempt.workspace.inventory()) == 3

    # A file beyond the limit is never dropped from the release set: the
    # inventory fails closed, so the change cannot be validated or published.
    attempt.workspace.write("d.txt", "beyond the limit")
    with pytest.raises(ReleaseInventoryError, match="the limit is 3"):
        attempt.workspace.fingerprint()
    with pytest.raises(ReleaseInventoryError, match="the limit is 3"):
        attempt.publish(_unguarded(), expected_fingerprint=at_limit)
    assert _snapshot(active.root) == before


def test_release_inventory_rejects_links_without_following_them(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret")
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write("app.txt", "app")
    try:
        os.symlink(outside, workspace.root / "linked", target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi

        # Unprivileged Windows accounts cannot create symlinks; a directory
        # junction is the equivalent escape there.
        _winapi.CreateJunction(str(outside), str(workspace.root / "linked"))

    with pytest.raises(ReleaseInventoryError, match="linked: symbolic links"):
        workspace.inventory()
    with pytest.raises(WorkspaceViolation, match="symbolic link"):
        workspace.read("linked/secret.txt")
    with pytest.raises(WorkspaceViolation, match="symbolic link"):
        workspace.write("linked/new.txt", "escape")
    assert not (outside / "new.txt").exists()


@pytest.mark.parametrize(
    "relative",
    [
        ".AGLOOM/playwright.json",
        ".agloom./playwright.json",
        "src/.Agloom/release.json",
        "app.txt:stream",
        "app.txt.",
        "app.txt ",
        "CON",
        "nul.txt",
        "a//b.txt",
        "./a.txt",
        "a/../../b.txt",
        "\\\\server\\share\\a.txt",
        "C:/Windows/a.txt",
        "/etc/passwd",
    ],
)
def test_writes_reject_non_portable_and_internal_paths(tmp_path, relative):
    workspace = SafeWorkspace(tmp_path / "workspace")
    with pytest.raises(WorkspaceViolation):
        workspace.write(relative, "forged")
    assert list(workspace.root.iterdir()) == []


def test_nested_or_case_variant_internal_directories_block_the_release(tmp_path):
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write("app.txt", "app")
    (workspace.root / "src" / ".agloom").mkdir(parents=True)
    (workspace.root / "src" / ".agloom" / "release.json").write_text("{}")
    with pytest.raises(ReleaseInventoryError, match=r"src/\.agloom: the internal"):
        workspace.fingerprint()


def test_acceptance_criteria_targets_are_validated_per_kind():
    def criterion(kind: str, target: str) -> dict[str, str]:
        return {"id": "AC-1", "description": "check", "kind": kind, "target": target}

    for kind, target in [
        ("file", "../outside.txt"),
        ("content", ".agloom/playwright.json"),
        ("file", "C:/Windows/win.ini"),
        ("command", "rm -rf /"),
        ("browser", "file:///etc/passwd"),
    ]:
        with pytest.raises(ValidationError):
            AcceptanceCriterion.model_validate(criterion(kind, target))
    assert AcceptanceCriterion.model_validate(criterion("file", "frontend\\App.tsx"))
    assert AcceptanceCriterion.model_validate(criterion("browser", "http://preview"))


def test_fingerprint_tracks_sources_but_not_internal_evidence(tmp_path):
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write("app.py", "print(1)")
    before = workspace.fingerprint()
    workspace.write_playwright_evidence(
        {"navigation_succeeded": True, "url": "u", "snapshot": "s"}
    )
    workspace.write_release_marker({"fingerprint": before})

    assert workspace.fingerprint() == before
    workspace.write("app.py", "print(2)")
    assert workspace.fingerprint() != before


def test_identical_sources_reuse_a_previous_check_result(tmp_path):
    boundary = RecordingBoundary()
    workspace = SafeWorkspace(tmp_path / "workspace", boundary)
    workspace.write(
        "backend/pyproject.toml",
        '[project]\nname = "api"\nversion = "0.1.0"\ndependencies = ["fastapi>=0.116,<1"]\n',
    )
    assert workspace.run_check("backend-test")["passed"] is True
    assert workspace.run_check("backend-test")["passed"] is True
    assert len(boundary.calls) == 1
    workspace.write("backend/test_app.py", "def test_ok(): pass")
    workspace.run_check("backend-test")
    assert len(boundary.calls) == 2


@pytest.mark.parametrize(
    "commands",
    [
        [["python", "-c", "print('not allowed')"]],
        [list(validation_executor.FRONTEND_INSTALL)] * 2,
    ],
)
def test_validation_executor_rejects_non_allowlisted_commands(commands, monkeypatch):
    def unexpected_execution(*args):
        pytest.fail("invalid pipeline reached the execution boundary")

    monkeypatch.setattr(validation_executor.boundary, "run_files", unexpected_execution)
    request = validation_executor.ExecutionRequest(
        files={"backend/test_app.py": "def test_ok(): pass"},
        commands=commands,
        timeout=10,
    )
    with pytest.raises(HTTPException, match="command pipeline is not allowlisted"):
        validation_executor.execute(request)


def test_validation_executor_rejects_workspace_traversal(tmp_path, monkeypatch):
    monkeypatch.setattr(
        validation_executor,
        "boundary",
        LocalExecutionBoundary(tmp_path / "executions", python_executable="python"),
    )
    request = validation_executor.ExecutionRequest(
        files={"../outside.py": "secret = True"},
        commands=[list(SafeWorkspace.BACKEND_TEST)],
        timeout=10,
    )
    with pytest.raises(HTTPException, match="path escapes"):
        validation_executor.execute(request)


@pytest.mark.parametrize(
    ("manifest", "message"),
    [
        (
            """
[project]
name = "bad"
version = "0.1.0"
dependencies = ["requests>=2"]
""",
            "dependency is not allowlisted",
        ),
        (
            """
[build-system]
requires = ["setuptools"]
build-backend = "setuptools.build_meta"
[project]
name = "bad"
version = "0.1.0"
dependencies = ["fastapi>=0.116"]
""",
            "build-system is not allowed",
        ),
        (
            """
[project]
name = "bad"
version = "0.1.0"
dependencies = ["fastapi @ https://attacker.invalid/package.whl"]
""",
            "unsafe version",
        ),
    ],
)
def test_backend_rejects_untrusted_dependencies_and_build_hooks(
    tmp_path, manifest, message
):
    workspace = SafeWorkspace(tmp_path / "workspace")
    workspace.write("backend/pyproject.toml", manifest.strip())
    with pytest.raises(WorkspaceViolation, match=message):
        workspace.run_check("backend-test")


def test_public_write_cannot_forge_internal_browser_evidence(tmp_path):
    workspace = SafeWorkspace(tmp_path / "workspace")
    forged = json.dumps(
        {
            "navigation_succeeded": True,
            "url": "http://target-preview",
            "snapshot": "Product preview ready",
        }
    )
    with pytest.raises(WorkspaceViolation, match="reserved for internal evidence"):
        workspace.write(".agloom/playwright.json", forged)
    assert not workspace.resolve(".agloom/playwright.json").exists()

    workspace.write_playwright_evidence(json.loads(forged))
    persisted = json.loads(workspace.resolve(".agloom/playwright.json").read_text())
    assert persisted["navigation_succeeded"] is True
    assert persisted["url"] == "http://target-preview"
