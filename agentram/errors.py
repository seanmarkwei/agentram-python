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
    "ConflictError",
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


class ConflictError(AgentRAMError):
    """409 - the assertion API could not give a single unambiguous answer.

    Raised in two situations, told apart by whether :attr:`assertions` is
    populated:

    **A contested key** (from :meth:`AgentRAM.current`). Two or more live
    assertions exist for the key and none supersedes the others, so returning
    one of them would be a guess. :attr:`assertions` holds every competing
    assertion, newest first, each with its ``assertion_id``, ``value``,
    ``written_by``, ``written_at`` and ``context``. Resolve it by asserting a
    new value that supersedes one of them::

        try:
            fact = ram.current("invoice_number")
        except ConflictError as conflict:
            for a in conflict.assertions:
                print(a["value"], "written by", a["written_by"])
            winner = conflict.assertions[0]          # newest
            ram.assert_fact("invoice_number", "1044", supersedes=winner["assertion_id"])

    **A stale supersede** (from :meth:`AgentRAM.assert_fact` or
    :meth:`AgentRAM.update_fact`). The assertion you tried to supersede stopped
    being current before your write landed, because someone else got there
    first. :attr:`assertions` is empty. Re-read the key and try again.

    If you would rather never see this on a read, pass
    ``resolve=LAST_WRITE_WINS`` to :meth:`AgentRAM.current` to accept the newest
    value. That is an explicit opt-in, and it carries last-write-wins's usual
    caveats, which is exactly why it is not the default.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        assertions: Optional[list] = None,
        key: Optional[str] = None,
        agent_id: Optional[str] = None,
    ):
        super().__init__(message, status_code=status_code)
        #: Competing live assertions, newest first. Empty for a stale supersede.
        self.assertions = assertions or []
        #: The key that is contested, when the server reported one.
        self.key = key
        #: The agent the contested key belongs to, when the server reported one.
        self.agent_id = agent_id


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


def error_for(
    status_code: int,
    message: str,
    *,
    payload: Optional[dict] = None,
) -> AgentRAMError:
    """Return the most specific error type for an HTTP status code.

    ``payload`` is the decoded response body, when there was one. A 409 carries
    the competing assertions in it, and they would otherwise be lost, so this is
    how they reach :class:`ConflictError`.
    """
    if status_code == 409:
        conflict = (payload or {}).get("conflict") or {}
        return ConflictError(
            message,
            status_code=409,
            assertions=conflict.get("assertions") or [],
            key=conflict.get("key"),
            agent_id=conflict.get("agent_id"),
        )
    if status_code in _STATUS_MAP:
        return _STATUS_MAP[status_code](message, status_code=status_code)
    if 500 <= status_code <= 599:
        return ServerError(message, status_code=status_code)
    return APIError(message, status_code=status_code)
