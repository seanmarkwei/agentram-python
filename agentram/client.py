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

from .errors import AgentRAMError, NotFoundError, ServerError, RateLimitError, error_for

__all__ = ["AgentRAM"]

DEFAULT_BASE_URL = "https://api.agentram.dev"
__version__ = "0.1.0"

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
            raise error_for(exc.code, _extract_error(exc)) from None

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
                message = _extract_error(exc)
                err = error_for(exc.code, message)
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
            raise error_for(0, payload.get("error", "Request failed."))
        if isinstance(payload, dict) and "data" in payload:
            return payload["data"]
        return payload

    def _absorb_credits(self, obj: Any) -> None:
        if isinstance(obj, dict):
            for field in ("credits_remaining", "credits"):
                if isinstance(obj.get(field), int):
                    self.credits_remaining = obj[field]
                    return


def _extract_error(exc: "urllib.error.HTTPError") -> str:
    """Pull the server's plain-language error message out of an HTTPError body."""
    try:
        payload = json.loads(exc.read().decode("utf-8"))
        if isinstance(payload, dict) and payload.get("error"):
            return str(payload["error"])
    except Exception:
        pass
    return f"HTTP {exc.code}"
