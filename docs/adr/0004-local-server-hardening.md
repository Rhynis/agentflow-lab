# 4. Harden the local server against the browser it runs in

- Status: accepted
- Date: 2026-12-08

## Context
A server on 127.0.0.1 is reachable by any web page the owner opens: a cross-site
`POST /api/run` could start model runs, and DNS rebinding could let a page read
transcripts through the API.

## Decision
- `dashboard/security.py`: reject a `Host` not in {127.0.0.1, localhost, ::1} (400);
  reject a non-GET request whose `Origin` is not this server (403); send CSP
  `default-src 'self'`, `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy:
  no-referrer`, and no `Server` header.
- Every request body is a pydantic model with bounded lengths and enumerated presets.

## Consequences
- Tests cover each rejection. Any new endpoint inherits the middleware.
- Opening the board from another machine on the LAN does not work, on purpose.
