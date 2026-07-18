# Security Policy

## Reporting a vulnerability
If you discover a security issue in this SDK, please email **hello@agentram.dev**
with "security" in the subject line, rather than opening a public issue. We aim
to acknowledge reports within a few days.

## How this client handles your API key
The client sends your AgentRAM API key in the `x-api-key` header over HTTPS only.
It does not log, cache, or persist your key anywhere. Keep your key out of source
control and out of any client-side/browser code.
