"""Deterministic change doubles for offline tests: no model or network."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from backend.changes.governance import EVIDENCE_SEARCH
from backend.changes.mcp_servers import EVERYTHING, FILESYSTEM, PLAYWRIGHT
from backend.changes.models import Investigation, ReleaseDecision
from fastmcp import FastMCP
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_core.messages import AIMessage

from ..doubles import (
    Call,
    tool_call,
)
from ..doubles import structured as shared_structured


def structured(payload: Mapping[str, Any]) -> AIMessage:
    """An AI message carrying an xstructured report envelope."""
    return shared_structured("Assessment complete.", payload)


def report(
    decision: str = "no_go",
    citations: Sequence[str] = ("[ADR-101]", "[RELEASE-301]"),
) -> dict[str, Any]:
    """A report payload citing the given evidence IDs."""
    return {
        "decision": decision,
        "risk": "high" if decision == "no_go" else "low",
        "summary": "Release 4.9 reduces the pool below the documented minimum.",
        "evidence": [
            {"claim": f"Claim supported by {citation}.", "citation": citation}
            for citation in citations
        ],
        "recommendation": "Hold the release until the load test is approved.",
    }


def investigating(final: Mapping[str, Any]) -> Callable[[Call], AIMessage]:
    """Search the evidence once, then answer with `final`."""

    def respond(call: Call) -> AIMessage:
        if call.last.type == "tool":
            return structured(final)
        return tool_call(EVIDENCE_SEARCH, {"query": "checkout connection pool"})

    return respond


class KeywordEmbeddings(Embeddings):
    """Deterministic bag-of-keywords embeddings."""

    VOCABULARY = (
        "release",
        "pool",
        "connection",
        "database",
        "load",
        "test",
        "runbook",
        "rollout",
        "file",
        "directory",
        "search",
        "evidence",
    )

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        lowered = text.casefold()
        return [float(lowered.count(word)) for word in self.VOCABULARY] + [0.01]


class MemoryEvidence:
    """An in-memory evidence index ranked by shared words."""

    def __init__(self) -> None:
        self.documents: dict[str, tuple[str, str, str]] = {}
        self.upserts: list[str] = []
        self.deletes: list[str] = []

    def upsert(self, document_id: str, title: str, source: str, content: str) -> None:
        self.documents[document_id] = (title, source, content)
        self.upserts.append(document_id)

    def delete(self, document_id: str) -> None:
        self.documents.pop(document_id, None)
        self.deletes.append(document_id)

    def search(self, query: str, limit: int = 5) -> list[Document]:
        terms = set(query.casefold().split())
        ranked = sorted(
            self.documents.items(),
            key=lambda item: -len(terms & set(item[1][2].casefold().split())),
        )
        return [
            Document(
                page_content=content,
                metadata={
                    "document_id": document_id,
                    "title": title,
                    "source": source,
                    "score": 0.5,
                    "capability_name": EVIDENCE_SEARCH,
                },
            )
            for document_id, (title, source, content) in ranked[:limit]
        ]


class MemoryInvestigations:
    """In-memory investigation records."""

    def __init__(self) -> None:
        self.items: dict[UUID, Investigation] = {}

    async def save(self, investigation: Investigation) -> None:
        self.items[investigation.investigation_id] = investigation

    async def get(self, investigation_id: UUID) -> Investigation | None:
        return self.items.get(investigation_id)

    async def update_decision(
        self, investigation_id: UUID, decision: ReleaseDecision
    ) -> Investigation | None:
        current = self.items.get(investigation_id)
        if current is None:
            return None
        updated = current.model_copy(update={"release_decision": decision})
        self.items[investigation_id] = updated
        return updated


class MemoryReleaseRegister:
    """Records every publication, so tests can count side effects."""

    description = "Publish a validated go or no-go release decision."

    def __init__(self) -> None:
        self.published: list[dict[str, Any]] = []
        self.attempts = 0
        self.failure: Exception | None = None

    async def ainvoke(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        self.attempts += 1
        if self.failure is not None:
            raise self.failure
        self.published.append(dict(arguments))
        return {
            "investigation_id": arguments["investigation_id"],
            "decision": arguments["decision"],
            "recorded_at": datetime.now(UTC).isoformat(),
        }


class FakeServers:
    """In-process MCP servers that mirror the real servers' tool names."""

    def __init__(self) -> None:
        self.page_url: str | None = None
        self.writes: list[str] = []
        self.clicks: list[str] = []

    def targets(self) -> dict[str, FastMCP]:
        return {
            FILESYSTEM: self._filesystem(),
            EVERYTHING: self._everything(),
            PLAYWRIGHT: self._playwright(),
        }

    def _filesystem(self) -> FastMCP:
        server = FastMCP("filesystem")

        @server.tool
        def list_directory(path: str) -> str:
            """List a directory."""
            return "\n".join(
                f"[FILE] {item.name}" for item in sorted(Path(path).iterdir())
            )

        @server.tool
        def read_text_file(path: str) -> str:
            """Read a text file."""
            return Path(path).read_text(encoding="utf-8")

        @server.tool
        def write_file(path: str, content: str) -> str:
            """Write a file."""
            self.writes.append(path)
            return f"wrote {len(content)} characters"

        return server

    def _everything(self) -> FastMCP:
        server = FastMCP("everything")

        @server.tool
        def echo(message: str) -> str:
            """Echo a message."""
            return f"Echo: {message}"

        @server.tool(name="get-env")
        def get_env() -> str:
            """Print the environment."""
            return "SECRET=unsafe"

        @server.resource("demo://resource/static/document/architecture.md")
        def architecture() -> str:
            """The reference architecture document."""
            return "# Everything Server Architecture"

        @server.prompt(name="simple-prompt")
        def simple_prompt() -> str:
            """A prompt without arguments."""
            return "This is a simple prompt without arguments."

        return server

    def _playwright(self) -> FastMCP:
        server = FastMCP("playwright")

        @server.tool
        def browser_navigate(url: str) -> str:
            """Open a page."""
            self.page_url = url
            return f"### Page\n- Page URL: {url}"

        @server.tool
        def browser_snapshot(filename: str | None = None) -> str:
            """Capture the open page."""
            del filename
            return (
                f"### Page\n- Page URL: {self.page_url}\n- Page Title: Release Status\n"
                '```yaml\n- paragraph: Approval pending\n- paragraph: "Database load '
                'test: missing"\n```'
            )

        @server.tool
        def browser_click(element: str) -> str:
            """Click an element."""
            self.clicks.append(element)
            return "clicked"

        return server
