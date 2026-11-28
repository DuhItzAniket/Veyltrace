# Veyltrace console

React + TypeScript (strict) UI built with Vite 8 and pnpm. It shows Veyltrace runs over the local gateway API: a case list, from which a run can be started, and a run view.

- Spec: [docs/06-gateway-and-console.md §5](../docs/06-gateway-and-console.md)
- Types: generated only, from `contracts/generated/ts`
- Data: the local gateway API (`http://127.0.0.1:8000/api/v1`)

```sh
pnpm -C console install
pnpm -C console dev      # start the gateway first: uv run python -m veyltrace_gateway
pnpm -C console check
```

**What this release has** (`src/App.tsx`, `src/views/`). Two routes:

- Case list (`/`): datasets and cases with each finished run's status, and a "Run" button with the AI mode (`off`, `record`, `replay`).
- Run view (`/runs/:runId`): run progress (polled), status banner, conformal candidate set, ranked table with trial badges and trial drawer, evidence table with filters and atom drawer, and the card's propagation path and timeline as plain lists.

**Not in this release:** the live view (`/live`) and its "Diagnose now" button, the propagation graph (Cytoscape.js), the timeline chart (ECharts), the proposals section, the card summary with its narrator line, and the receipt and replay view (06 §5.2 sections e–i; e and f ship only as the plain lists above). In the live demo these are gateway API calls and the `veyltrace replay` CLI ([docs/06-live-demo.md](../docs/06-live-demo.md)). `cytoscape` and `echarts` stay in `package.json` although nothing imports them, because removing them would change `pnpm-lock.yaml`; they do not reach the built bundle.

**Toolchain.** Vite 8, React 19, TypeScript 5.9 (`strict`, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`), type-checked ESLint (`no-explicit-any` is an error), Prettier (Markdown and `src/fixtures/` excluded) and Vitest with Testing Library on jsdom, over gateway responses captured in `src/fixtures/`. API calls go through a thin typed `fetch` wrapper (`src/api.ts`) because `contracts/generated/ts/api` has no `paths` map for openapi-fetch. Set `VITE_GATEWAY_ORIGIN` (e.g. in `.env.development.local`) to point the dev server at a gateway other than `http://127.0.0.1:8000`. `packageManager` pins pnpm 12.11.2 for Corepack and CI; CI runs Node 24.
