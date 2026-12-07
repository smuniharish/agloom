"""Evidence refresh: complete identity-set diffs kept consistent with the index."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from refresh_engine import RefreshEngine, RefreshRequest, RefreshStatus

from backend.config import EVIDENCE_POLICY_FILE
from backend.evidence.agent import WorkspaceRefreshSource, evidence_refresh_engine
from backend.evidence.models import Source
from backend.evidence.policy import load_policy, run_policy
from backend.evidence.validation import EvidenceLoopObserver
from tests.evidence.support import SOURCES, TEST_PRINCIPAL, MemoryStore

TENANT = TEST_PRINCIPAL.tenant_id


def revised(source: Source, revision: str, extra: str = "") -> Source:
    return source.model_copy(
        update={"revision": revision, "body": f"{source.body}{extra}"}
    )


def added() -> Source:
    return Source(
        id="VENDOR-DR-004",
        title="Disaster recovery",
        uri="https://trust.example.com/dr",
        revision="2026-10-05",
        body="Backups are restored and tested every quarter.",
    )


class RecordingStore(MemoryStore):
    """Counts index writes and fails the next ones on request."""

    def __init__(self) -> None:
        super().__init__()
        self.writes: list[tuple[str, str]] = []
        self.failures = 0

    def _write(self, action: str, source_id: str) -> None:
        if self.failures:
            self.failures -= 1
            raise ConnectionError("index unavailable")
        self.writes.append((action, source_id))

    async def upsert_source(self, source: Source) -> bool:
        self._write("upsert", source.id)
        return await super().upsert_source(source)

    async def delete_source(self, source_id: str) -> bool:
        self._write("delete", source_id)
        return await super().delete_source(source_id)


class Workspace:
    def __init__(self, tmp_path: Path, sources: list[Source]) -> None:
        self.path = tmp_path / "sources.json"
        self.source = WorkspaceRefreshSource(self.path)
        self.write(sources)

    def write(self, sources: list[Source]) -> None:
        self.path.write_text(
            json.dumps([source.model_dump(mode="json") for source in sources]),
            encoding="utf-8",
        )


async def setup(
    tmp_path: Path, barrier
) -> tuple[Workspace, RecordingStore, EvidenceLoopObserver, RefreshEngine]:
    workspace = Workspace(tmp_path, list(SOURCES))
    store = RecordingStore()
    observer = EvidenceLoopObserver(
        await store.search("evidence"),
        ["encryption"],
        revision_provider=workspace.source,
    )
    policy = run_policy(
        policy=load_policy(EVIDENCE_POLICY_FILE),
        store=barrier,
        tenant_id=TENANT,
        run_id=uuid4(),
        requested_by=TEST_PRINCIPAL.subject,
    )
    engine = evidence_refresh_engine(store, observer, policy, workspace.source)
    return workspace, store, observer, engine


def revisions(sources: list[Source]) -> dict[str, str]:
    return {source.id: source.revision for source in sources}


async def refresh(engine: RefreshEngine):
    return await engine.refresh(RefreshRequest())


async def test_identity_sets_detect_additions_modifications_and_deletions(tmp_path):
    workspace = Workspace(tmp_path, list(SOURCES))
    source = workspace.source
    assert not source.has_newer_revisions(list(SOURCES))
    assert source.has_newer_revisions(SOURCES[:2])
    workspace.write(SOURCES[:2])
    assert source.has_newer_revisions(list(SOURCES))
    workspace.write([revised(SOURCES[0], "2026-10-01"), *SOURCES[1:]])
    assert source.has_newer_revisions(list(SOURCES))
    workspace.write([])
    assert source.has_newer_revisions(list(SOURCES))
    assert not source.has_newer_revisions([])


async def test_addition_is_indexed_and_reaches_the_run(tmp_path, barrier):
    workspace, store, observer, engine = await setup(tmp_path, barrier)
    workspace.write([*SOURCES, added()])
    assert observer.revision_provider.has_newer_revisions(observer.sources)

    result = await refresh(engine)

    assert result.status is RefreshStatus.SUCCESS
    assert store.writes == [("upsert", "VENDOR-DR-004")]
    assert "VENDOR-DR-004" in await store.source_revisions()
    assert "VENDOR-DR-004" in revisions(observer.sources)
    assert not observer.revision_provider.has_newer_revisions(observer.sources)


async def test_modification_replaces_the_indexed_revision(tmp_path, barrier):
    workspace, store, observer, engine = await setup(tmp_path, barrier)
    workspace.write([revised(SOURCES[0], "2026-10-01", " Keys rotate."), *SOURCES[1:]])

    await refresh(engine)

    assert store.writes == [("upsert", SOURCES[0].id)]
    assert (await store.source_revisions())[SOURCES[0].id] == "2026-10-01"
    current = next(item for item in observer.sources if item.id == SOURCES[0].id)
    assert current.body.endswith("Keys rotate.")
    assert not observer.revision_provider.has_newer_revisions(observer.sources)


async def test_deletion_removes_the_source_from_the_index_and_the_run(
    tmp_path, barrier
):
    workspace, store, observer, engine = await setup(tmp_path, barrier)
    deleted = SOURCES[2].id
    workspace.write(SOURCES[:2])
    assert observer.revision_provider.has_newer_revisions(observer.sources)

    result = await refresh(engine)

    assert result.deleted_count == 1
    assert store.writes == [("delete", deleted)]
    assert deleted not in await store.source_revisions()
    assert deleted not in {source.id for source in await store.search("evidence")}
    assert deleted not in revisions(observer.sources)
    assert not observer.revision_provider.has_newer_revisions(observer.sources)


async def test_stale_index_entries_unknown_to_the_run_are_deleted(tmp_path, barrier):
    workspace, store, observer, engine = await setup(tmp_path, barrier)
    stale = SOURCES[2].id
    observer.delete_source(stale)
    workspace.write(SOURCES[:2])

    await refresh(engine)

    assert store.writes == [("delete", stale)]
    assert stale not in await store.source_revisions()


async def test_simultaneous_changes_are_applied_together(tmp_path, barrier):
    workspace, store, observer, engine = await setup(tmp_path, barrier)
    expected = [revised(SOURCES[0], "2026-10-01"), SOURCES[1], added()]
    workspace.write(expected)

    result = await refresh(engine)

    assert result.status is RefreshStatus.SUCCESS
    assert sorted(store.writes) == sorted(
        [
            ("delete", SOURCES[2].id),
            ("upsert", SOURCES[0].id),
            ("upsert", "VENDOR-DR-004"),
        ]
    )
    assert await store.source_revisions() == revisions(expected)
    assert revisions(observer.sources) == revisions(expected)


async def test_empty_workspace_empties_the_index(tmp_path, barrier):
    workspace, store, observer, engine = await setup(tmp_path, barrier)
    workspace.write([])

    result = await refresh(engine)

    assert result.deleted_count == len(SOURCES)
    assert await store.source_revisions() == {}
    assert observer.sources == []
    assert not observer.revision_provider.has_newer_revisions(observer.sources)
    store.writes.clear()
    await refresh(engine)
    assert store.writes == []


async def test_failed_refresh_keeps_a_consistent_state_and_retries(tmp_path, barrier):
    workspace, store, observer, engine = await setup(tmp_path, barrier)
    expected = [revised(SOURCES[0], "2026-10-01"), SOURCES[1], added()]
    workspace.write(expected)
    before_index = await store.source_revisions()
    before_run = revisions(observer.sources)
    store.failures = 3

    failed = await refresh(engine)

    assert failed.status is not RefreshStatus.SUCCESS
    assert failed.errors
    assert await store.source_revisions() == before_index
    assert revisions(observer.sources) == before_run
    assert observer.revision_provider.has_newer_revisions(observer.sources)

    retried = await refresh(engine)

    assert retried.status is RefreshStatus.SUCCESS
    assert await store.source_revisions() == revisions(expected)
    assert revisions(observer.sources) == revisions(expected)
    assert not observer.revision_provider.has_newer_revisions(observer.sources)


async def test_partially_failed_refresh_redoes_only_the_remainder(tmp_path, barrier):
    workspace, store, observer, engine = await setup(tmp_path, barrier)
    expected = [revised(SOURCES[0], "2026-10-01"), SOURCES[1]]
    workspace.write(expected)
    store.failures = 1

    first = await refresh(engine)

    assert len(first.errors) == 1
    assert len(store.writes) == 1
    store.writes.clear()

    await refresh(engine)

    assert len(store.writes) == 1
    assert await store.source_revisions() == revisions(expected)
    assert revisions(observer.sources) == revisions(expected)


async def test_repeated_refreshes_are_idempotent(tmp_path, barrier):
    workspace, store, observer, engine = await setup(tmp_path, barrier)
    expected = [revised(SOURCES[0], "2026-10-01"), SOURCES[1], added()]
    workspace.write(expected)
    await refresh(engine)
    store.writes.clear()

    for _ in range(3):
        again = await refresh(engine)
        assert again.status is RefreshStatus.SUCCESS
        assert again.refreshed_count == 0
    assert store.writes == []
    assert await store.source_revisions() == revisions(expected)
    assert revisions(observer.sources) == revisions(expected)
