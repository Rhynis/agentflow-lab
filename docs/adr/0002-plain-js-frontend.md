# 2. Plain JavaScript, no build step, for the dashboard UI

- Status: accepted
- Date: 2026-12-08

## Context
The UI is one page: a draggable node board, a side panel, a live event stream.
A framework would add a Node toolchain, a build, and a second dependency audit to a
Python repo whose users start it with `python -m dashboard.server`.

## Decision
Classic scripts under `dashboard/static/js/` (`i18n.js`, `board.js`, `panels.js`,
`main.js`), SVG for edges, CSS in one file. No CDN: the page works offline and the
Content-Security-Policy allows only `'self'`.

## Consequences
- Zero frontend install, zero bundle. Files are served as-is.
- No type-checker runs on the JS. Since Phase 2.4 (#25) a Playwright test (`pytest -m ui`,
  one CI leg) loads the page in headless Chromium and fails on any console error, a broken
  demo run, flow editing, session follow or the language switch. If the UI grows past a few
  hundred lines per file, revisit (TypeScript + a build).
