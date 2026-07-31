# Changelog

All notable changes to this project are documented here.

## 0.2.0 - 2026-07-31
Temporal memory: assertions. An append-only log for facts that change over time,
alongside the existing flat store. Purely additive, nothing existing changes.
- `assert_fact()` records a fact, optionally superseding a named earlier one.
- `update_fact()` replaces whatever is current, linking the supersede for you.
- `current()` returns the assertion that is true now, with its provenance.
- `retire()` ends a fact with no replacement, keeping it in the history.
- `list_facts()` returns everything currently true for an agent, one entry per
  key, with contested keys flagged rather than guessed.
- `history()` returns the full chain for a key, newest first.
- New `ConflictError` for contested keys, carrying every competing assertion so
  you can resolve it, plus `LAST_WRITE_WINS` for the explicit opt-out.
- Error handling now keeps the response body, not just the message, so the
  competing assertions in a 409 reach the caller.

## 0.1.0 - 2026-07-17
Initial release.
- `AgentRAM` client with `store`, `recall`, `delete`, `list`, `search`, and the
  shared-namespace variants (`store_shared`, `recall_shared`, `list_shared`,
  `create_namespace`).
- `credits()` balance check and a static `register()` helper.
- Typed errors under `AgentRAMError` (`AuthError`, `InsufficientCreditsError`,
  `RateLimitError`, `NotFoundError`, `ServerError`, `BadRequestError`, `APIError`).
- Automatic retry on 429 and 5xx responses with backoff.
- Zero third-party dependencies (standard library only).
