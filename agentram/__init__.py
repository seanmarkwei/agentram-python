"""AgentRAM - persistent memory for AI agents, in two API calls.

Quickstart
----------
>>> from agentram import AgentRAM
>>> ram = AgentRAM(api_key="agentram_...", agent_id="agent-01")
>>> ram.store("user_language", "French")
>>> ram.recall("user_language")
'French'

Get an API key (1,000 free credits, no card) at https://agentram.dev
"""

from .client import AgentRAM, __version__
from .errors import (
    AgentRAMError,
    APIError,
    AuthError,
    BadRequestError,
    InsufficientCreditsError,
    NotFoundError,
    RateLimitError,
    ServerError,
)

__all__ = [
    "AgentRAM",
    "AgentRAMError",
    "APIError",
    "AuthError",
    "BadRequestError",
    "InsufficientCreditsError",
    "NotFoundError",
    "RateLimitError",
    "ServerError",
    "__version__",
]
