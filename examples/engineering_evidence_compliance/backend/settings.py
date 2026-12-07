"""Configuration read from environment variables."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .auth import Credential, CredentialsError, parse_principals
from .egress import (
    DEFAULT_MAX_REDIRECTS,
    Resolver,
    UrlPolicy,
    UrlRejected,
    parse_internal_host,
)

ROOT = Path(__file__).resolve().parent.parent
APPLICATION_ID = "engineering-evidence-compliance"

_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})


class SettingsError(ValueError):
    """Raised when the environment does not describe a valid configuration."""


@dataclass(frozen=True, slots=True)
class Settings:
    """Non-secret runtime configuration of both feature areas.

    Credentials (the model API key and Langfuse keys) are read from the
    environment where they are used and are never stored here; API principals
    hold only SHA-256 digests of their bearer tokens.
    """

    database_url: str
    model: str
    model_base_url: str
    ollama_url: str
    embedding_model: str
    policies_file: Path
    compliance_workspace: Path
    changes_workspace: Path
    target_site_url: str
    mcp_launcher: str
    browser_executable: str | None
    browser_channel: str | None
    browser_sandbox: bool
    browser_output_dir: Path
    observability_enabled: bool
    audit_timeout: float
    investigation_timeout: float
    approval_ttl_seconds: float
    egress_allowed_ports: frozenset[int] = frozenset({80, 443})
    egress_internal_hosts: tuple[str, ...] = ()
    egress_max_redirects: int = DEFAULT_MAX_REDIRECTS
    credentials: tuple[Credential, ...] = ()

    def url_policy(self, resolver: Resolver | None = None) -> UrlPolicy:
        """Return the outbound URL policy this configuration describes."""
        return UrlPolicy(
            allowed_ports=self.egress_allowed_ports,
            internal_hosts=self.egress_internal_hosts,
            max_redirects=self.egress_max_redirects,
            resolver=resolver,
        )

    @classmethod
    def from_environment(cls, environ: Mapping[str, str] | None = None) -> Settings:
        """Read the configuration from `environ` (the process environment by default).

        Raises:
            SettingsError: If a required variable is missing or a value is invalid.
        """
        env = os.environ if environ is None else environ
        database_url = env.get("DATABASE_URL", "").strip()
        if not database_url:
            raise SettingsError("DATABASE_URL is required")
        launcher = env.get("MCP_SERVER_LAUNCHER", "npx").strip() or "npx"
        if launcher not in {"npx", "installed"}:
            raise SettingsError("MCP_SERVER_LAUNCHER must be 'npx' or 'installed'")
        target = (
            env.get("TARGET_SITE_URL", "http://target-site/changes").strip().rstrip("/")
        )
        ports = frozenset(
            _port(item) for item in _items(env.get("EGRESS_ALLOWED_PORTS", "80,443"))
        )
        if not ports:
            raise SettingsError("EGRESS_ALLOWED_PORTS needs at least one port")
        internal_hosts = tuple(_items(env.get("EGRESS_INTERNAL_HOSTS", "")))
        try:
            for entry in internal_hosts:
                parse_internal_host(entry)
        except UrlRejected as error:
            raise SettingsError(f"EGRESS_INTERNAL_HOSTS: {error}") from error
        try:
            UrlPolicy(allowed_ports=ports, internal_hosts=internal_hosts).endpoint(
                target
            )
        except UrlRejected as error:
            raise SettingsError(f"TARGET_SITE_URL: {error}") from error
        try:
            credentials = parse_principals(env.get("API_PRINCIPALS", ""))
        except CredentialsError as error:
            raise SettingsError(str(error)) from error
        workspace = ROOT / "workspace"
        return cls(
            database_url=database_url,
            model=env.get("EXPLABS_MODEL", "gpt-5.6-luna"),
            model_base_url=env.get(
                "EXPLABS_BASE_URL", "https://api.experientiallabs.ai/v1"
            ),
            ollama_url=env.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/"),
            embedding_model=env.get("OLLAMA_EMBED_MODEL", "all-minilm"),
            policies_file=Path(
                env.get("POLICIES_FILE", str(ROOT / "data" / "policies.json"))
            ).resolve(),
            compliance_workspace=Path(
                env.get("COMPLIANCE_WORKSPACE_DIR", str(workspace / "compliance"))
            ).resolve(),
            changes_workspace=Path(
                env.get("CHANGES_WORKSPACE_DIR", str(workspace / "changes"))
            ).resolve(),
            target_site_url=target,
            mcp_launcher=launcher,
            browser_executable=env.get("BROWSER_EXECUTABLE") or None,
            browser_channel=env.get("BROWSER_CHANNEL") or None,
            browser_sandbox=_flag(env, "BROWSER_SANDBOX", default=True),
            browser_output_dir=Path(
                env.get(
                    "BROWSER_OUTPUT_DIR",
                    str(Path(tempfile.gettempdir()) / APPLICATION_ID / "browser"),
                )
            ),
            observability_enabled=_flag(env, "METRICS_ENABLED", default=False),
            audit_timeout=_number(env, "AUDIT_TIMEOUT_SECONDS", 240.0),
            investigation_timeout=_number(env, "INVESTIGATION_TIMEOUT_SECONDS", 240.0),
            approval_ttl_seconds=_number(env, "APPROVAL_TTL_SECONDS", 86_400.0),
            egress_allowed_ports=ports,
            egress_internal_hosts=internal_hosts,
            egress_max_redirects=_number(
                env, "EGRESS_MAX_REDIRECTS", DEFAULT_MAX_REDIRECTS, int
            ),
            credentials=credentials,
        )


def model_api_key(environ: Mapping[str, str] | None = None) -> str | None:
    """Return the model API key from the environment, if it is configured."""
    env = os.environ if environ is None else environ
    return env.get("EXPLABS_API_KEY") or None


def _items(raw: str) -> list[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


def _port(raw: str) -> int:
    if not raw.isdigit() or not 0 < int(raw) < 65536:
        raise SettingsError(f"EGRESS_ALLOWED_PORTS has an invalid port {raw!r}")
    return int(raw)


def _flag(env: Mapping[str, str], name: str, *, default: bool) -> bool:
    raw = env.get(name, "").strip().casefold()
    if not raw:
        return default
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    raise SettingsError(f"{name} must be a boolean")


def _number[T: (int, float)](
    env: Mapping[str, str], name: str, default: T, kind: type[T] = float
) -> T:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = kind(raw)
    except ValueError as error:
        raise SettingsError(f"{name} must be a number") from error
    if value <= 0:
        raise SettingsError(f"{name} must be positive")
    return value
