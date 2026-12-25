"""Fail-closed owner authentication for Publication Operation Ledger resolution.

The project has a single owner: the operator and the approver are the same person.
Segregation of duties is not available and is recorded as an accepted risk. The two
owner-resolution functions accept only an owner credential; the recorded identity is
derived from the configured owner id, never from a caller-supplied string.
"""

from __future__ import annotations

import hmac

from app.config import settings


class OwnerAuthenticationError(RuntimeError):
    """Owner resolution was refused because owner authentication was not proven."""


def authenticate_owner(credential: str | None) -> str:
    """Return the configured owner identity after a constant-time credential check.

    Fails closed when the owner identity or token is not configured, when the
    credential is missing, or when it does not match the configured token. No secret
    value is included in the raised error.
    """
    expected_token = settings.publication_owner_token or ""
    owner_id = (settings.publication_owner_id or "").strip()
    if not expected_token.strip() or not owner_id:
        raise OwnerAuthenticationError(
            "publication owner authentication is not configured"
        )
    candidate = credential if isinstance(credential, str) else ""
    if not candidate or not hmac.compare_digest(
        candidate.encode("utf-8"), expected_token.encode("utf-8")
    ):
        raise OwnerAuthenticationError("publication owner credential is invalid")
    return owner_id
