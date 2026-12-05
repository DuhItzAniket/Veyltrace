// Capture the console's real verdict view of the synth-ai-record fixture run for the film's laptop.
//   PLAYWRIGHT_CORE=<dir> [CHROME_EXE=<chrome>] node capture_verdict.mjs <console_dir> <out_dir> [window_width_css=960]
// PLAYWRIGHT_CORE is a folder with playwright-core installed (`npm i playwright-core`, tested with
// 1.55); CHROME_EXE is optional, else Playwright's own Chromium (`npx playwright-core install chromium`).
// <console_dir> is a checkout's console/ with a fresh `pnpm build` (dist/). Playwright serves dist/
// itself and answers /api/v1 from console/src/fixtures, mapping routes the way the console's own
// test gateway does (console/src/test/gateway.tsx). No server, no network, no real data.
// Writes verdict_full.png (the whole page, for checking) and console_verdict.png (2560x1600, from the
// tab row down: the page title with the run and case ids is cut off).
import { existsSync, readFileSync, mkdirSync } from "node:fs";
import { join, extname } from "node:path";
import { createRequire } from "node:module";
if (!process.env.PLAYWRIGHT_CORE) {
  console.error("set PLAYWRIGHT_CORE to a folder with playwright-core installed (see the header)");
  process.exit(2);
}
const { chromium } = createRequire(join(process.env.PLAYWRIGHT_CORE, "noop.js"))("playwright-core");

const [consoleDir, out, width] = process.argv.slice(2);
// a narrower window (the real responsive layout) makes the card's text bigger on the film's screen
const W = Number(width ?? "960");
const H = Math.round((W * 1600) / 2560);
const dist = join(consoleDir, "dist");
const fx = join(consoleDir, "src", "fixtures");
const ai = join(fx, "synth-ai-record");
const runId = JSON.parse(readFileSync(join(ai, "status.json"), "utf8")).run_id;
mkdirSync(out, { recursive: true });

const types = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml",
  ".png": "image/png", ".woff2": "font/woff2", ".json": "application/json" };
const json = (route, body, status = 200) =>
  route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
const file = (p) => JSON.parse(readFileSync(p, "utf8"));
const notFound = { error: { code: "not_found", message: "not in the capture stub" } };

const browser = await chromium.launch({ executablePath: process.env.CHROME_EXE || undefined });
const ctx = await browser.newContext({ viewport: { width: W, height: 1000 }, deviceScaleFactor: 2560 / W, colorScheme: "light" });
await ctx.addInitScript(() => {
  localStorage.setItem("veyltrace.onboarded", "1");
  localStorage.setItem("veyltrace.theme", "light");
});
const page = await ctx.newPage();
const seen = [];
await page.route("http://localhost:18997/**", async (route) => {
  const url = new URL(route.request().url());
  const path = url.pathname;
  if (path.startsWith("/api/v1/")) {
    const p = path.slice("/api/v1".length);
    seen.push(p + url.search);
    if (p === "/health") return json(route, file(join(fx, "health.json")));
    if (p === "/datasets") return json(route, file(join(fx, "datasets.json")));
    if (p === "/cases") return json(route, file(join(fx, "cases-synth.json")));
    if (p === "/runs") return json(route, file(join(fx, "runs-synth.json")));
    const m = /^\/runs\/([0-9a-f]{16})(?:\/(.*))?$/.exec(p);
    if (!m || m[1] !== runId) return json(route, notFound, 404);
    const rest = m[2] ?? "";
    if (rest === "") return json(route, file(join(ai, "status.json")));
    if (rest === "evidence") {
      const all = file(join(ai, "evidence.json"));
      const q = url.searchParams;
      const rows = all.items.filter((r) => (q.get("candidate") ?? r.candidate) === r.candidate
        && (q.get("kind") ?? r.kind) === r.kind && (q.get("origin") ?? r.origin) === r.origin);
      const limit = Number(q.get("limit") ?? "200"), offset = Number(q.get("offset") ?? "0");
      return json(route, { items: rows.slice(offset, offset + limit), total: rows.length, limit, offset });
    }
    if (rest === "series") {
      const f = join(ai, `series-${url.searchParams.get("service")}-${url.searchParams.get("signal")}.json`);
      return json(route, existsSync(f) ? file(f) : []);
    }
    const f = join(ai, `${rest}.json`);
    return existsSync(f) ? json(route, file(f)) : json(route, notFound, 404);
  }
  const p = join(dist, path === "/" ? "index.html" : path);
  const target = existsSync(p) && extname(p) ? p : join(dist, "index.html");  // SPA fallback
  return route.fulfill({ status: 200, contentType: types[extname(target)] ?? "application/octet-stream",
    body: readFileSync(target) });
});
await page.goto(`http://localhost:18997/runs/${runId}`, { waitUntil: "networkidle" });
await page.waitForTimeout(800);
await page.screenshot({ path: join(out, "verdict_full.png"), fullPage: true });
// crop: from the section tabs (Verdict, Candidates, ...) down, W x H CSS px = 2560x1600. The
// window is not scrolled, so the Verdict tab is the active one (a taller page marked Candidates).
await page.evaluate(() => window.scrollTo(0, 0));
await page.waitForTimeout(300);
const tab = page.getByText("Verdict", { exact: true }).first();
const top = Math.max(0, Math.round((await tab.boundingBox()).y) - 14);
if (top + H > 1000) throw new Error(`tab row too low: ${top}`);
await page.screenshot({ path: join(out, "console_verdict.png"), clip: { x: 0, y: top, width: W, height: H } });
console.log("run", runId, "crop top", top, "api", JSON.stringify(seen));
await browser.close();
