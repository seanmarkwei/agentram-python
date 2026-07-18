"""Exception types raised by the AgentRAM client.

All errors inherit from :class:`AgentRAMError`, so a single ``except
AgentRAMError`` will catch anything the client raises. Each carries the HTTP
``status_code`` (when there was a response) and the server's plain-language
``message``.
"""

from __future__ import annotations

from typing import Optional

__all__ = [
    "AgentRAMError",
    "BadRequestError",
    "AuthError",
    "InsufficientCreditsError",
    "NotFoundError",
    "RateLimitError",
    "ServerError",
    "APIError",
]


class AgentRAMError(Exception):
    """Base class for every error raised by the client."""

    def __init__(self, message: str, *, status_code: Optional[int] = None):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class BadRequestError(AgentRAMError):
    """400 - missing or invalid parameters."""


class AuthError(AgentRAMError):
    """401 - missing or invalid API key."""


class InsufficientCreditsError(AgentRAMError):
    """402 - the account's credit balance is zero. Top up at agentram.dev/#pricing."""


class NotFoundError(AgentRAMError):
    """404 - the memory does not exist or has expired.

    Note: :meth:`AgentRAM.recall` and :meth:`AgentRAM.recall_shared` return
    ``None`` instead of raising this, and :meth:`AgentRAM.delete` returns
    ``False``. It is raised only where a missing resource is unexpected.
    """


class RateLimitError(AgentRAMError):
    """429 - too many requests (the limit is 60 requests/minute per API key)."""


class ServerError(AgentRAMError):
    """5xx - something went wrong on AgentRAM's side. Safe to retry shortly."""


class APIError(AgentRAMError):
    """Any other non-success response."""


_STATUS_MAP = {
    400: BadRequestError,
    401: AuthError,
    402: InsufficientCreditsError,
    404: NotFoundError,
    429: RateLimitError,
}


def error_for(status_code: int, message: str) -> AgentRAMError:
    """Return the most specific error type for an HTTP status code."""
    if status_code in _STATUS_MAP:
        return _STATUS_MAP[status_code](message, status_code=status_code)
    if 500 <= status_code <= 599:
        return ServerError(message, status_code=status_code)
    return APIError(message, status_code=status_code)
