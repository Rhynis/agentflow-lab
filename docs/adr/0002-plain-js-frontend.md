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
- No type-checker and no unit tests run on the JS; the server tests check that the page
  and scripts are served, and changes to the UI are verified by loading the page.
  If the UI grows past a few hundred lines per file, revisit (TypeScript + a build).
