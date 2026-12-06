"""Process configuration read from the environment.

`AppSettings` holds what the API and the worker share; `ProductSettings` and
`EvidenceSettings` hold each area's options. Worker, approval, and policy-store
options are read from one set of variables, so both areas of one process always
agree. Credentials (database password, model key, Langfuse keys) are read where
they are used and never stored on these objects.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
EVIDENCE_POLICY_FILE = Path(__file__).resolve().parent / "evidence" / "policy.json"
DEFAULT_PLAYWRIGHT_EXECUTABLE = Path("/usr/local/bin/agloom-chromium")
DEFAULT_MODEL = "gpt-5.6-luna"
DEFAULT_MODEL_BASE_URL = "https://api.experientiallabs.ai/v1"
DEFAULT_CORS_ORIGIN = "http://localhost:5182"
_TRUE = frozenset({"1", "true", "yes", "on"})


def env_flag(name: str, default: bool = False) -> bool:
    """Return a boolean environment variable."""
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip().casefold() in _TRUE


def _positive_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    try:
        value = int(raw) if raw and raw.strip() else default
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if value < 1:
        raise ValueError(f"{name} must be at least 1")
    return value


def _require_database_url() -> str:
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is required")
    return database_url


def _worker_concurrency() -> int:
    return _positive_int("WORKER_CONCURRENCY", 2)


@dataclass(frozen=True)
class ProductSettings:
    """Options of the Product area: private workspaces, validation, and releases."""

    database_url: str
    projects_root: Path = APP_ROOT / "workspace" / "projects"
    preview_url: str = "http://target-preview"
    validation_executor_url: str | None = None
    browser_validation: bool = True
    playwright_executable: str | None = None
    playwright_browser: str | None = None
    policy_file: Path | None = None
    policy_schema: str = "agentbarrier"
    require_separate_approver: bool = False
    worker_concurrency: int = 2
    worker_poll_interval: float = 5.0
    shutdown_grace_seconds: float = 30.0
    embedded_worker: bool = False
    model: str = DEFAULT_MODEL
    model_base_url: str = DEFAULT_MODEL_BASE_URL

    @classmethod
    def from_env(cls) -> ProductSettings:
        executable = os.getenv("PLAYWRIGHT_EXECUTABLE_PATH")
        if executable is None and DEFAULT_PLAYWRIGHT_EXECUTABLE.exists():
            executable = str(DEFAULT_PLAYWRIGHT_EXECUTABLE)
        policy_file = os.getenv("PRODUCT_POLICY_FILE")
        return cls(
            database_url=_require_database_url(),
            projects_root=Path(
                os.getenv(
                    "PRODUCT_PROJECTS_ROOT", str(APP_ROOT / "workspace" / "projects")
                )
            ),
            preview_url=os.getenv("TARGET_PREVIEW_URL", "http://target-preview").rstrip(
                "/"
            ),
            validation_executor_url=os.getenv("VALIDATION_EXECUTOR_URL") or None,
            browser_validation=env_flag("PRODUCT_BROWSER_VALIDATION", True),
            playwright_executable=executable or None,
            playwright_browser=os.getenv("PLAYWRIGHT_BROWSER") or None,
            policy_file=Path(policy_file) if policy_file else None,
            policy_schema=os.getenv("AGENTBARRIER_SCHEMA", "agentbarrier"),
            require_separate_approver=env_flag("REQUIRE_SEPARATE_APPROVER"),
            worker_concurrency=_worker_concurrency(),
            worker_poll_interval=float(os.getenv("WORKER_POLL_SECONDS", "5")),
            shutdown_grace_seconds=float(os.getenv("WORKER_SHUTDOWN_TIMEOUT", "30")),
            embedded_worker=env_flag("WORKER_IN_API"),
            model=os.getenv("EXPLABS_MODEL", DEFAULT_MODEL),
            model_base_url=os.getenv("EXPLABS_BASE_URL", DEFAULT_MODEL_BASE_URL),
        )


@dataclass(frozen=True)
class EvidenceSettings:
    """Options of the Evidence area. Model credentials are read by the model factory."""

    database_url: str | None
    queue: str = "evidence"
    worker_concurrency: int = 2
    worker_in_api: bool = False
    max_attempts: int = 3
    retry_backoff_seconds: int = 5
    stalled_after_seconds: float = 60.0
    policy_file: Path = EVIDENCE_POLICY_FILE
    barrier_schema: str = "agentbarrier"
    require_separate_approver: bool = False

    @classmethod
    def from_env(cls) -> EvidenceSettings:
        return cls(
            database_url=os.getenv("DATABASE_URL") or None,
            queue=os.getenv("EVIDENCE_QUEUE", "evidence"),
            worker_concurrency=_worker_concurrency(),
            worker_in_api=env_flag("WORKER_IN_API"),
            max_attempts=_positive_int("EVIDENCE_JOB_MAX_ATTEMPTS", 3),
            retry_backoff_seconds=_positive_int(
                "EVIDENCE_JOB_RETRY_BACKOFF_SECONDS", 5
            ),
            stalled_after_seconds=float(
                _positive_int("EVIDENCE_STALLED_JOB_SECONDS", 60)
            ),
            policy_file=Path(os.getenv("EVIDENCE_POLICY_FILE") or EVIDENCE_POLICY_FILE),
            barrier_schema=os.getenv("AGENTBARRIER_SCHEMA", "agentbarrier"),
            require_separate_approver=env_flag("REQUIRE_SEPARATE_APPROVER"),
        )

    def require_database(self) -> str:
        """Return the database URL or fail with a clear error."""
        if not self.database_url:
            raise RuntimeError("DATABASE_URL is required")
        return self.database_url


@dataclass(frozen=True)
class AppSettings:
    """What the API and the worker of one deployment share."""

    product: ProductSettings
    evidence: EvidenceSettings
    cors_origins: tuple[str, ...] = (DEFAULT_CORS_ORIGIN,)
    worker_name: str = "studio-worker"
    worker_in_api: bool = False

    @classmethod
    def from_env(cls) -> AppSettings:
        return cls(
            product=ProductSettings.from_env(),
            evidence=EvidenceSettings.from_env(),
            cors_origins=tuple(
                origin.strip()
                for origin in os.getenv("CORS_ORIGINS", DEFAULT_CORS_ORIGIN).split(",")
                if origin.strip()
            ),
            worker_name=os.getenv("WORKER_NAME", "studio-worker"),
            worker_in_api=env_flag("WORKER_IN_API"),
        )

    @property
    def database_url(self) -> str:
        return self.product.database_url
