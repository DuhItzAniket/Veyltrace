# Veyltrace console

React + TypeScript (strict) UI built with Vite 8 and pnpm. It shows Veyltrace runs: case list; run view with status banner, conformal candidate set, ranked candidates with trial badges, evidence atoms, propagation graph (Cytoscape.js), timeline (ECharts 6), incident card, receipt and replay status; a live view of the gateway's receiver; and a Connection screen for a remote gateway. The desktop and phone apps ([apps/veyltrace](../apps/veyltrace/README.md)) show this same build.

- Spec: [docs/06-gateway-and-console.md §5](../docs/06-gateway-and-console.md)
- Types: generated only, from `contracts/generated/ts`
- Data: the gateway API (`/api/v1`): same origin when the gateway serves the console, else the saved connection

```sh
pnpm -C console install
pnpm -C console dev      # start the gateway first: uv run python -m veyltrace_gateway
pnpm -C console check
pnpm -C console build    # console/dist, which the gateway serves at http://127.0.0.1:8000/
```

**Status (v1.0).** App shell with the Veyltrace mark, navigation (Cases, Live, Connection), a gateway health chip from `/health` and a light/dark/system theme switch; design tokens in `src/styles.css` (white and green light theme, dark theme, WCAG AA pairs, Inter bundled from `@fontsource-variable/inter`); responsive down to 360 px. Case list (`/`) with each run's job state, AI mode and verdict status, and the new-run AI mode defaulting to the gateway's. Run view (`/runs/:runId`): 14-step progress from the run's event stream with 2 s polling as fallback, status banner with "k of n mandatory trials passed" from the run's `config.lock.json`, conformal candidate set, ranked table with trial badges and trial sheet, AI provenance and telemetry panel, propagation graph (Cytoscape.js) with a table view, timeline (ECharts 6) of the root, runner-up and entry service with the alert, windows, onset and changes marked and a table view, incident card (summary with cite chips, evidence, why-not, asks, next steps, narrator line, card.md download), the evidence table with filters and atom sheet, the claim_check matrix, the proposals panel (AI on) and the receipt with a Replay button. The graph and chart load as separate chunks. Live (`/live`): receiver state from `/health` and the live dataset's runs; buffer stats, RED charts, watcher state and "Diagnose now" are not in the console yet (the gateway serves them, 06 §3.4). Connection (`/connection`): gateway URL and access token for this device ([docs/06 §5.6](../docs/06-gateway-and-console.md)); a 401 opens it.

Toolchain: Vite 8, React 19, TypeScript 5.9 (`strict`, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`), type-checked ESLint (`no-explicit-any` is an error), Prettier (Markdown and `src/fixtures/` excluded) and Vitest with Testing Library on jsdom, over gateway responses captured in `src/fixtures/`. API calls go through a thin typed `fetch` wrapper (`src/api.ts`): the generated `paths` map in `contracts/generated/ts/api` types every route and body, and the wrapper keeps the runtime origin, the token and the 401 redirect in one place. Cytoscape.js and ECharts 6.1 load with `React.lazy`; Vitest replaces both with stand-ins (`src/test/setup.tsx`) because jsdom has no canvas.

Dev server against another gateway: set `VITE_GATEWAY_ORIGIN` (e.g. in `.env.development.local`), or save the origin on the Connection screen, and add the dev origin to that gateway's `api.cors_origins`. For example, `VITE_GATEWAY_ORIGIN=http://127.0.0.1:8107 pnpm -C console dev --port 5187`. `packageManager` pins pnpm 12.11.2 for Corepack and CI; CI runs Node 24.
