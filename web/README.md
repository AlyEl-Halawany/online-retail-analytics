# Retail customer intelligence, frontend

A frontend for a retail customer intelligence platform: RFM segments, cohort retention,
customer 360, campaign simulation, a watchlist, an executive budget brief, model health and
admin. Built against a typed mock API, so the whole product runs before the backend exists.

![Segment explorer, dark](docs/screenshots/segments-dark-1440.png)

## What this is

The data is a real retail transaction book: about 1.07M raw rows cleaned to 779K, 36,969
invoices, 5,878 identifiable customers and GBP 17.37M of revenue over 25 months. The mock
generates fixtures at that scale, with the real segment names and revenue magnitudes, from a
seeded generator, so the layouts are exercised at the size the product actually serves and
the screenshots are reproducible.

Four roles use it, and they do not see the same product:

| Role | Destinations |
| --- | --- |
| Analyst | Segments, Customers, Audiences, Health |
| Marketing manager | Audiences, Segments, Simulation, Watchlist, Customers |
| Executive | Budget, Segments, Health |
| Administrator | Health, Admin, Segments, Customers, Audiences, Watchlist |

The screens:

- **Segments.** Ten ordered rules assign every customer a label, and the rules are on the
  page next to the labels. Values are intervals. Cohort retention is a triangle that shows
  censoring honestly.
- **Customers and Customer 360.** Filters live in the URL so a filtered list survives a
  refresh. A customer with two source keys is shown as two identities, flagged, never merged.
- **Audiences.** Every saved audience carries the scoring run and model it was pinned to,
  what it would be today, what changed run by run, and whether a campaign has frozen it.
- **Simulation.** Every assumption is visible and editable, the naive multiplication is shown
  beside the incremental range, and the caveats are part of the response.
- **Watchlist.** Thresholds the user sets, with the match count beside each rule so a
  threshold that fires constantly is visible as a bad threshold.
- **Budget.** Where the retention budget goes this month, with the numbers, the assumptions
  and what the numbers do not support on one screen.
- **Health.** Last successful scoring run, score freshness, drift, quality checks, and a
  corrections table of numbers an earlier build published.
- **Admin.** Roles, and an audit trail of who viewed or exported high-value data.

## Design

The design system, the two token layers, the chart decisions and the things this interface
refuses to do are in [DESIGN.md](DESIGN.md).

The short version: one ground, hairlines instead of containers, mono type for every label,
number and identifier, a command bar with a palette, and navigation shaped by role. Two
complete token layers, light and dark, both checked for contrast in the test suite.

## Stack

- React 19, TypeScript in strict mode (`noUncheckedIndexedAccess`, `verbatimModuleSyntax`)
- Vite, CSS Modules over token files (no utility framework)
- d3 scales and shapes, hand-drawn SVG marks
- Vitest and Testing Library for unit and screen tests
- Playwright for the end-to-end pass and the screenshots

## Running it

```bash
npm install
npm run dev          # http://localhost:5173
npm run typecheck
npm test             # unit, screen and keyboard tests
npm run build
npm run preview
npm run shots        # every screen, both themes, desktop and narrow
```

`npm run shots` builds first, serves `dist/` and writes `docs/screenshots/`. It needs a
Chrome or Chromium binary; set `CHROME_PATH` if it is not at `/usr/bin/google-chrome`.

## The API boundary

`src/api/contract.ts` is the only place a wire shape exists. `src/api/client.ts` is the only
module that talks to a transport, and it exports one interface, `RetailApi`. The mock in
`src/api/mock/` implements it. When the real service lands, a `createHttpApi` replaces the
mock behind that interface and nothing under `src/routes` or `src/components` changes.

Two shapes are load-bearing rather than convenient:

- `ScoreBasis` is **required** on every response that carries a score (`asOf`,
  `modelVersion`, `featureSetVersion`, `runId`, `stale`, `fallback`). A component cannot
  render a score without its provenance, because the type will not let it.
- There is no `Customer` with a merged identity. There is a `CustomerProfile` holding
  `SourceIdentity[]` and an `identityStatus`. The source data has no key to merge on, so the
  type does not offer one.

## Tests

```
src/design/__tests__/tokens.test.ts        both token layers complete, contrast in both themes
src/api/mock/__tests__/fixtures.test.ts    fixtures add up; censoring, bands and identity rules
src/components/__tests__/table.test.tsx    grid semantics and keyboard navigation
src/app/__tests__/screens.test.tsx         five screens mounted against the real mock
```

43 tests. The token test is the one that earns its keep: it caught a quaternary ink at
4.06:1 on the light ground, below AA for the small mono labels that use it.

## Layout

```
src/api/        contract, client (the swap point), mock fixtures and handlers
src/app/        shell, routing, session, role-shaped navigation, theme
src/charts/     cohort heatmap, revenue with band, segment distribution, sparkline
src/components/ command bar, rail, table, route frame, primitives
src/design/     formatting, WCAG contrast, runtime chart tokens
src/routes/     one directory per surface
src/styles/     token layers and global reset
docs/           screenshots
```

## Screenshots

`docs/screenshots/` holds every screen in both themes at 1440px and 420px:
`<screen>-<theme>-<width>.png`.
