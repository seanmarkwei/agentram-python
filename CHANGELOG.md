# Changelog

All notable changes to this project are documented here.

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
