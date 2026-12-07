"""Bearer-token authentication and role checks of the HTTP API.

Principals are configured in `API_PRINCIPALS` as a JSON list:

    [{"subject": "ada", "tenant": "demo", "roles": ["auditor"],
      "token_sha256": "<hex SHA-256 of the bearer token>"}]

Only token digests are configured, so the environment never holds a usable
token. Requests carry `Authorization: Bearer <token>`; the principal a token
maps to is the only identity the API trusts, for example as the reviewer of
an approval. With no principals configured every protected endpoint answers
401.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Callable, Coroutine, Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer


class Role(StrEnum):
    """What a principal may do."""

    AUDITOR = "auditor"
    COMPLIANCE_OFFICER = "compliance_officer"
    INVESTIGATOR = "investigator"
    RELEASE_MANAGER = "release_manager"


@dataclass(frozen=True, slots=True)
class Principal:
    """An authenticated caller."""

    subject: str
    tenant: str
    roles: frozenset[Role]


@dataclass(frozen=True, slots=True)
class Credential:
    """A principal and the SHA-256 digest of its bearer token."""

    token_sha256: str
    principal: Principal


class CredentialsError(ValueError):
    """Raised when `API_PRINCIPALS` is malformed."""


_DIGEST = re.compile(r"[0-9a-f]{64}")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,127}")


def token_digest(token: str) -> str:
    """Return the hex SHA-256 digest `API_PRINCIPALS` stores for `token`."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def parse_principals(raw: str) -> tuple[Credential, ...]:
    """Parse the `API_PRINCIPALS` JSON document.

    Raises:
        CredentialsError: If the document or an entry is invalid.
    """
    if not raw.strip():
        return ()
    try:
        entries = json.loads(raw)
    except json.JSONDecodeError as error:
        raise CredentialsError("API_PRINCIPALS must be a JSON list") from error
    if not isinstance(entries, list):
        raise CredentialsError("API_PRINCIPALS must be a JSON list")
    credentials: list[Credential] = []
    for entry in entries:
        credential = _credential(entry)
        if any(
            c.token_sha256 == credential.token_sha256
            or c.principal.subject == credential.principal.subject
            for c in credentials
        ):
            raise CredentialsError("API_PRINCIPALS repeats a subject or token digest")
        credentials.append(credential)
    return tuple(credentials)


def _credential(entry: object) -> Credential:
    if not isinstance(entry, dict):
        raise CredentialsError("Each API_PRINCIPALS entry must be an object")
    subject = entry.get("subject")
    tenant = entry.get("tenant", "demo")
    digest = entry.get("token_sha256")
    roles = entry.get("roles")
    if not isinstance(subject, str) or not _NAME.fullmatch(subject):
        raise CredentialsError("An API_PRINCIPALS subject is missing or invalid")
    if not isinstance(tenant, str) or not _NAME.fullmatch(tenant):
        raise CredentialsError(f"The tenant of {subject} is invalid")
    if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
        raise CredentialsError(
            f"The token_sha256 of {subject} must be a lowercase hex SHA-256 digest"
        )
    if not isinstance(roles, list) or not roles:
        raise CredentialsError(f"{subject} needs at least one role")
    try:
        parsed = frozenset(Role(role) for role in roles)
    except ValueError as error:
        raise CredentialsError(f"{subject} has an unknown role") from error
    return Credential(digest, Principal(subject, tenant, parsed))


class Authenticator:
    """Maps bearer tokens to the configured principals."""

    def __init__(self, credentials: Iterable[Credential]) -> None:
        self._credentials = tuple(credentials)

    def authenticate(self, token: str) -> Principal | None:
        """Return the principal `token` belongs to, or None."""
        digest = token_digest(token)
        match = None
        for credential in self._credentials:
            if hmac.compare_digest(digest, credential.token_sha256):
                match = credential.principal
        return match


_bearer = HTTPBearer(auto_error=False)


async def authenticated(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    """Return the caller's principal; 401 without a valid bearer token."""
    authenticator: Authenticator = request.app.state.authenticator
    principal = (
        authenticator.authenticate(credentials.credentials)
        if credentials is not None
        else None
    )
    if principal is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "A valid bearer token is required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return principal


def require(*roles: Role) -> Callable[..., Coroutine[Any, Any, Principal]]:
    """Return a dependency that admits principals holding any of `roles`."""
    allowed = frozenset(roles)

    async def dependency(
        principal: Annotated[Principal, Depends(authenticated)],
    ) -> Principal:
        if not principal.roles & allowed:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Your role does not permit this action"
            )
        return principal

    return dependency
