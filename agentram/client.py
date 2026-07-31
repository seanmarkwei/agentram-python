"""Synchronous client for the AgentRAM memory API.

Zero third-party dependencies: this module uses only the Python standard
library, so ``pip install agentram`` pulls in nothing else.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

from .errors import (
    AgentRAMError,
    ConflictError,
    NotFoundError,
    ServerError,
    RateLimitError,
    error_for,
)

__all__ = ["AgentRAM", "LAST_WRITE_WINS"]

DEFAULT_BASE_URL = "https://api.agentram.dev"
__version__ = "0.2.0"

#: The only value ``resolve=`` accepts on :meth:`AgentRAM.current`. Deliberately
#: spelled out: it is last-write-wins, with last-write-wins's failure mode, and
#: nobody should opt into that by accident. Use the constant to avoid a typo,
#: which the server rejects rather than quietly ignoring.
LAST_WRITE_WINS = "last-write-wins"

# A "memory record" as returned by list()/search():
# {"key": str, "value": str, "created_at": str, "expires_at": Optional[str]}
Record = Dict[str, Any]


class AgentRAM:
    """A thin, typed client over the AgentRAM REST API.

    Example
    -------
    >>> from agentram import AgentRAM
    >>> ram = AgentRAM(api_key="agentram_...", agent_id="agent-01")
    >>> ram.store("user_language", "French")
    >>> ram.recall("user_language")
    'French'

    Parameters
    ----------
    api_key:
        Your AgentRAM API key (looks like ``agentram_...``). Get one at
        https://agentram.dev by signing up (1,000 free credits, no card).
    agent_id:
        A default agent identifier used by the personal-memory methods when you
        do not pass ``agent_id=`` explicitly. Handy so you are not repeating it
        on every call.
    base_url, timeout, max_retries:
        Rarely needed. ``max_retries`` retries idempotent failures on 429 and
        5xx with exponential backoff.

    Notes
    -----
    After every request that reports a balance, ``self.credits_remaining`` is
    updated, so you can read it without spending another call.
    """

    def __init__(
        self,
        api_key: str,
        agent_id: Optional[str] = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 30.0,
        max_retries: int = 2,
    ):
        if not api_key:
            raise ValueError("api_key is required. Get one at https://agentram.dev")
        self.api_key = api_key
        self.agent_id = agent_id
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self.credits_remaining: Optional[int] = None

    # ------------------------------------------------------------------ #
    # Personal memory (scoped to an agent_id)                            #
    # ------------------------------------------------------------------ #
    def store(
        self,
        key: str,
        value: str,
        *,
        ttl_days: Optional[int] = None,
        agent_id: Optional[str] = None,
    ) -> None:
        """Store (or overwrite) a memory. Costs 1 credit.

        ``ttl_days`` optionally expires the memory automatically; once expired,
        reads return not-found and it drops out of lists and searches.
        """
        body: Dict[str, Any] = {"agent_id": self._agent(agent_id), "key": key, "value": value}
        if ttl_days is not None:
            body["ttl_days"] = ttl_days
        self._request("POST", "/memory", body=body)

    def recall(self, key: str, *, agent_id: Optional[str] = None) -> Optional[str]:
        """Return a stored value, or ``None`` if it is missing or expired. Costs 1 credit."""
        try:
            data = self._request("GET", "/memory", params={"agent_id": self._agent(agent_id), "key": key})
        except NotFoundError:
            return None
        return data.get("value") if isinstance(data, dict) else None

    def delete(self, key: str, *, agent_id: Optional[str] = None) -> bool:
        """Permanently delete a memory. Returns ``True`` if one was removed,
        ``False`` if it did not exist. Costs 1 credit."""
        try:
            data = self._request("DELETE", "/memory", body={"agent_id": self._agent(agent_id), "key": key})
        except NotFoundError:
            return False
        return bool(data.get("deleted", True)) if isinstance(data, dict) else True

    def list(self, *, agent_id: Optional[str] = None, limit: int = 50) -> List[Record]:
        """List all memories for an agent, most recent first. Costs 1 credit.

        ``limit`` defaults to 50 (max 200)."""
        data = self._request("GET", "/memories", params={"agent_id": self._agent(agent_id), "limit": limit})
        return data if isinstance(data, list) else []

    def search(self, q: str, *, agent_id: Optional[str] = None) -> List[Record]:
        """Case-insensitive text search across keys and values. Costs 1 credit.

        No embeddings or configuration; plain substring matching, most recent
        first."""
        data = self._request("GET", "/memory/search", params={"agent_id": self._agent(agent_id), "q": q})
        return data if isinstance(data, list) else []

    # ------------------------------------------------------------------ #
    # Shared memory (scoped to a namespace, for multi-agent setups)      #
    # ------------------------------------------------------------------ #
    def create_namespace(self, label: str) -> Record:
        """Create a shared namespace several agents can read and write. Free.

        Returns ``{"namespace_key": ..., "label": ...}``. Keep the
        ``namespace_key`` safe; it is the credential for that shared pool."""
        return self._request("POST", "/namespace", body={"label": label})

    def store_shared(
        self, namespace_key: str, key: str, value: str, *, ttl_days: Optional[int] = None
    ) -> None:
        """Store a memory in a shared namespace. Costs 1 credit."""
        body: Dict[str, Any] = {"namespace_key": namespace_key, "key": key, "value": value}
        if ttl_days is not None:
            body["ttl_days"] = ttl_days
        self._request("POST", "/memory/shared", body=body)

    def recall_shared(self, namespace_key: str, key: str) -> Optional[str]:
        """Return a value from a shared namespace, or ``None``. Costs 1 credit."""
        try:
            data = self._request("GET", "/memory/shared", params={"namespace_key": namespace_key, "key": key})
        except NotFoundError:
            return None
        return data.get("value") if isinstance(data, dict) else None

    def list_shared(self, namespace_key: str, *, limit: int = 50) -> List[Record]:
        """List all memories in a shared namespace. Costs 1 credit."""
        data = self._request("GET", "/memories/shared", params={"namespace_key": namespace_key, "limit": limit})
        return data if isinstance(data, list) else []

    # ------------------------------------------------------------------ #
    # Temporal memory: assertions                                        #
    # ------------------------------------------------------------------ #
    # Assertions are an append-only log for facts that change over time. Where
    # store()/recall() overwrite in place and keep no history, an assertion
    # records who wrote a value, when, and which earlier value it replaced.
    #
    # This is a separate keyspace from store()/recall(). An assertion named
    # "invoice_number" and a memory named "invoice_number" are unrelated and do
    # not see each other.

    def assert_fact(
        self,
        key: str,
        value: str,
        *,
        supersedes: Optional[str] = None,
        valid_until: Optional[str] = None,
        ttl_days: Optional[int] = None,
        written_by: Optional[str] = None,
        context: Optional[str] = None,
        agent_id: Optional[str] = None,
    ) -> Record:
        """Record a fact as a new assertion. Costs 1 credit.

        Pass ``supersedes`` with the ``assertion_id`` of the assertion this one
        replaces. Without it, the write simply appends: if something is already
        live for this key, the key becomes *contested* and the next read raises
        :class:`ConflictError` rather than guessing between them.

        Most of the time you want :meth:`update_fact`, which links the supersede
        for you. Use this directly when you already know the ``assertion_id``,
        which is the case when resolving a conflict.

        ``written_by`` and ``context`` are free-form provenance: an agent name
        and a project or session tag. ``valid_until`` (an ISO 8601 instant) or
        ``ttl_days`` (a rolling window) set when the fact stops being true. Give
        one or the other, never both.

        Returns the created assertion, including its ``assertion_id``.
        """
        body: Dict[str, Any] = {
            "agent_id": self._agent(agent_id),
            "key": key,
            "value": value,
        }
        if supersedes is not None:
            body["supersedes"] = supersedes
        if valid_until is not None:
            body["valid_until"] = valid_until
        if ttl_days is not None:
            body["ttl_days"] = ttl_days
        if written_by is not None:
            body["written_by"] = written_by
        if context is not None:
            body["context"] = context
        return self._request("POST", "/assertion", body=body)

    def update_fact(
        self,
        key: str,
        value: str,
        *,
        valid_until: Optional[str] = None,
        ttl_days: Optional[int] = None,
        written_by: Optional[str] = None,
        context: Optional[str] = None,
        agent_id: Optional[str] = None,
    ) -> Record:
        """Replace whatever is current for this key. Costs 2 credits.

        The everyday way to change a fact. It reads what is current, writes the
        new value linked to it as a supersede, and falls back to a plain first
        assertion when nothing is live yet. That link is what keeps the key from
        becoming contested, so in the ordinary single-writer case you never see
        a conflict at all.

        Two credits because it is a read plus a write.

        Raises :class:`ConflictError` in two cases, both of which need you:

        * The key is *already* contested. Choosing a winner is not something
          this method will do silently, so it hands you the competing
          assertions to pick from.
        * Another writer changed the key between the read and the write. Your
          supersede target went stale. Call this again; the retry reads the new
          current value.
        """
        aid = self._agent(agent_id)
        try:
            snapshot = self._request(
                "GET", "/assertion", params={"agent_id": aid, "key": key}
            )
            supersedes = (
                snapshot.get("assertion_id") if isinstance(snapshot, dict) else None
            )
        except NotFoundError:
            # Nothing live yet, so this is the key's first assertion.
            supersedes = None

        return self.assert_fact(
            key,
            value,
            supersedes=supersedes,
            valid_until=valid_until,
            ttl_days=ttl_days,
            written_by=written_by,
            context=context,
            agent_id=aid,
        )

    def current(
        self,
        key: str,
        *,
        resolve: Optional[str] = None,
        agent_id: Optional[str] = None,
    ) -> Optional[Record]:
        """Return the assertion that is currently true for this key. Costs 1 credit.

        Returns ``None`` when nothing is live, either because the key was never
        asserted, or it was retired, or it passed its ``valid_until``.

        The returned record carries the value plus its provenance::

            fact = ram.current("invoice_number")
            fact["value"]         # '1043'
            fact["written_by"]    # 'billing-agent'
            fact["written_at"]    # '2026-07-31T...'
            fact["assertion_id"]  # pass to assert_fact(supersedes=...)

        Raises :class:`ConflictError` if the key is contested, rather than
        picking one of the competing values. Pass ``resolve=LAST_WRITE_WINS`` to
        accept the newest instead, which is safe to pass on every call: it does
        nothing at all unless there is a real conflict.
        """
        params: Dict[str, Any] = {"agent_id": self._agent(agent_id), "key": key}
        if resolve is not None:
            params["resolve"] = resolve
        try:
            data = self._request("GET", "/assertion", params=params)
        except NotFoundError:
            return None
        return data if isinstance(data, dict) else None

    def retire(
        self,
        key: str,
        *,
        written_by: Optional[str] = None,
        context: Optional[str] = None,
        agent_id: Optional[str] = None,
    ) -> bool:
        """Mark a key as no longer true, with nothing replacing it. Costs 1 credit.

        Use this when a fact stopped being the case and no new value took its
        place. Afterwards :meth:`current` returns ``None``, but the history is
        kept: the retirement is itself recorded as an assertion, with its own
        ``written_by`` and timestamp, so you can always see who ended it and
        when.

        That is the difference from :meth:`delete`, which erases a flat memory
        outright and leaves no trace.

        Returns ``True`` if something was retired, ``False`` if nothing was live.
        """
        body: Dict[str, Any] = {"agent_id": self._agent(agent_id), "key": key}
        if written_by is not None:
            body["written_by"] = written_by
        if context is not None:
            body["context"] = context
        try:
            self._request("POST", "/assertion/retire", body=body)
        except NotFoundError:
            return False
        return True

    def list_facts(
        self,
        *,
        resolve: Optional[str] = None,
        limit: int = 50,
        agent_id: Optional[str] = None,
    ) -> List[Record]:
        """Return everything currently true for an agent, one entry per key. Costs 1 credit.

        The answer to "what does this agent know?". Each entry carries its
        ``key``, ``value`` and provenance, plus ``assertion_id`` so you can
        supersede it without fetching the key again.

        A **contested** key (two live values, neither replacing the other) comes
        back marked ``contested: True`` with **no value**, because guessing one
        across a whole list is the same mistake as guessing on a single read::

            for fact in ram.list_facts():
                if fact["contested"]:
                    print(fact["key"], "needs resolving")
                else:
                    print(fact["key"], "=", fact["value"])

        To see which values are competing, read that one key with
        :meth:`current`, which raises :class:`ConflictError` carrying them.

        Pass ``resolve=LAST_WRITE_WINS`` to fill contested entries in with the
        newest value instead. They stay marked ``contested`` so you can still
        tell which ones were a judgement call.

        Retired keys and keys past their ``valid_until`` do not appear at all.
        ``limit`` defaults to 50 (max 200); getting exactly ``limit`` entries
        back means there may be more.
        """
        params: Dict[str, Any] = {"agent_id": self._agent(agent_id), "limit": limit}
        if resolve is not None:
            params["resolve"] = resolve
        data = self._request("GET", "/assertions", params=params)
        if isinstance(data, dict):
            found = data.get("assertions")
            return found if isinstance(found, list) else []
        return []

    def history(
        self,
        key: str,
        *,
        limit: int = 50,
        agent_id: Optional[str] = None,
    ) -> List[Record]:
        """Return every assertion ever written for this key, newest first. Costs 1 credit.

        The audit trail: each entry carries its ``value``, ``state``
        (``live``, ``superseded`` or ``retired``), the ``supersedes`` link to
        the assertion it replaced, and its provenance. This is what turns
        "why does the agent still think X?" into something you can read.

        ``limit`` defaults to 50 (max 200). Getting exactly ``limit`` entries
        back means there may be more, so raise the limit to see further.
        """
        data = self._request(
            "GET",
            "/assertion/history",
            params={"agent_id": self._agent(agent_id), "key": key, "limit": limit},
        )
        if isinstance(data, dict):
            found = data.get("assertions")
            return found if isinstance(found, list) else []
        return []

    # ------------------------------------------------------------------ #
    # Account                                                            #
    # ------------------------------------------------------------------ #
    def credits(self) -> Optional[int]:
        """Return the current credit balance (free, costs nothing)."""
        data = self._request("GET", "/credits")
        bal = data.get("credits") if isinstance(data, dict) else None
        if bal is not None:
            self.credits_remaining = bal
        return bal

    @classmethod
    def register(cls, email: str, *, base_url: str = DEFAULT_BASE_URL, timeout: float = 30.0) -> None:
        """Request an API key by email (free). The key is emailed to you.

        This is a convenience for scripted onboarding; most people just sign up
        at https://agentram.dev."""
        url = base_url.rstrip("/") + "/register"
        payload = json.dumps({"email": email}).encode("utf-8")
        req = urllib.request.Request(
            url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
        )
        try:
            urllib.request.urlopen(req, timeout=timeout).read()
        except urllib.error.HTTPError as exc:  # pragma: no cover - network
            message, payload = _extract_error(exc)
            raise error_for(exc.code, message, payload=payload) from None

    # ------------------------------------------------------------------ #
    # Internals                                                          #
    # ------------------------------------------------------------------ #
    def _agent(self, agent_id: Optional[str]) -> str:
        chosen = agent_id or self.agent_id
        if not chosen:
            raise ValueError(
                "No agent_id given. Pass agent_id= to this call, or set a default "
                "when constructing AgentRAM(api_key, agent_id='...')."
            )
        return chosen

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        body: Optional[Dict[str, Any]] = None,
    ) -> Any:
        url = self.base_url + path
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            url = url + "?" + urllib.parse.urlencode(clean)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"x-api-key": self.api_key}
        if data is not None:
            headers["Content-Type"] = "application/json"

        attempt = 0
        while True:
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read().decode("utf-8")
                return self._parse(raw)
            except urllib.error.HTTPError as exc:
                message, payload = _extract_error(exc)
                err = error_for(exc.code, message, payload=payload)
                if isinstance(err, (RateLimitError, ServerError)) and attempt < self.max_retries:
                    time.sleep(0.5 * (2 ** attempt))
                    attempt += 1
                    continue
                raise err from None
            except urllib.error.URLError as exc:  # network / DNS / timeout
                if attempt < self.max_retries:
                    time.sleep(0.5 * (2 ** attempt))
                    attempt += 1
                    continue
                raise AgentRAMError(f"Network error contacting AgentRAM: {exc.reason}") from None

    def _parse(self, raw: str) -> Any:
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            raise AgentRAMError("Could not parse response from AgentRAM.") from None

        # Track balance whether it is reported top-level or inside data.
        self._absorb_credits(payload)
        if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
            self._absorb_credits(payload["data"])

        if isinstance(payload, dict) and payload.get("success") is False:
            raise error_for(0, payload.get("error", "Request failed."), payload=payload)
        if isinstance(payload, dict) and "data" in payload:
            return payload["data"]
        return payload

    def _absorb_credits(self, obj: Any) -> None:
        if isinstance(obj, dict):
            for field in ("credits_remaining", "credits"):
                if isinstance(obj.get(field), int):
                    self.credits_remaining = obj[field]
                    return


def _extract_error(exc: "urllib.error.HTTPError") -> tuple:
    """Pull the error message *and* the decoded body out of an HTTPError.

    The body is returned as well as the message because a 409 carries the
    competing assertions inside it. Keeping only the message would throw away
    the very thing the caller needs to resolve the conflict.
    """
    try:
        payload = json.loads(exc.read().decode("utf-8"))
        if isinstance(payload, dict):
            return (str(payload.get("error") or f"HTTP {exc.code}"), payload)
    except Exception:
        pass
    return (f"HTTP {exc.code}", {})
