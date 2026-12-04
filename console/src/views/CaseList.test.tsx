import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import runsSynth from "../fixtures/runs-synth.json";
import { CONFIRMED, health, renderAt, stubGateway } from "../test/gateway";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("case list", () => {
  it("lists the synth cases with system, sources and each run's state, AI mode and verdict", async () => {
    stubGateway();
    renderAt("/");
    const row = (await screen.findByText("067c1ba0c360")).closest("tr");
    expect(row).not.toBeNull();
    const cells = within(row as HTMLElement);
    expect(cells.getByText("other")).toBeTruthy();
    const sources = within(cells.getByRole("list", { name: "Sources" }));
    expect(sources.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "✔metrics",
      "✔logs",
      "✔traces",
      "✔events",
    ]);
    // The verdict status comes from the run's own verdict, fetched once the run is done.
    const link = await cells.findByRole("link", { name: `${CONFIRMED} done AI off CONFIRMED` });
    expect(link.getAttribute("href")).toBe(`/runs/${CONFIRMED}`);
    expect(screen.getByText("5 cases")).toBeTruthy();
  });

  it("says which sources a case is missing, in words", async () => {
    stubGateway({
      "/cases": {
        items: [
          {
            case_id: "0123456789ab",
            dataset: "synth",
            system: "ob",
            sources: { metrics: true, logs: true, traces: true, events: false },
            runs: [],
          },
        ],
        total: 1,
        limit: 50,
        offset: 0,
      },
    });
    renderAt("/?dataset=synth");
    const row = within((await screen.findByText("0123456789ab")).closest("tr") as HTMLElement);
    expect(row.getByText("events missing")).toBeTruthy();
  });

  it("warns before an AI record run when the gateway cannot reach the model", async () => {
    // Final review of #679: such a run showed `done` with no sign that the model was unreachable.
    // AI off by default, so the gateway stays ok and says why in `reason` (06 §3.2, #685).
    const reason = "AI is off; its model runtime (ollama) does not answer, which only AI record runs need.";
    stubGateway({ "/health": { ...health, reason, ai: { ...health.ai, reachable: false } } });
    renderAt("/");
    await screen.findByText("AI model offline (optional)");
    const row = within((await screen.findByText("067c1ba0c360")).closest("tr") as HTMLElement);
    const select = row.getByLabelText<HTMLSelectElement>("AI mode for 067c1ba0c360");
    expect(within(select).getByRole("option", { name: "AI record (model unreachable)" })).toBeTruthy();
    expect(row.queryByText(/cannot reach the model/)).toBeNull();
    fireEvent.change(select, { target: { value: "record" } });
    expect(row.getByText(/cannot reach the model/)).toBeTruthy();
  });

  it("opens a benchmark dataset before the live one, and counts one case in the singular", async () => {
    stubGateway({
      "/datasets": [
        { dataset: "live", cases: 1 },
        { dataset: "synth", cases: 1 },
      ],
      "/cases": {
        items: [
          {
            case_id: "0123456789ab",
            dataset: "synth",
            system: "ob",
            sources: { metrics: true, logs: true, traces: true, events: true },
            runs: [],
          },
        ],
        total: 1,
        limit: 50,
        offset: 0,
      },
    });
    renderAt("/");
    expect(await screen.findByText("0123456789ab")).toBeTruthy();
    expect(screen.getByLabelText<HTMLSelectElement>("Dataset").value).toBe("synth");
    expect(screen.getByText("1 case")).toBeTruthy();
    expect(screen.getByRole("option", { name: "live (1 case)" })).toBeTruthy();
  });

  it("defaults the AI mode of a new run to the gateway's default from /health", async () => {
    stubGateway({ "/health": { ...health, ai: { ...health.ai, default_mode: "record" } } });
    renderAt("/");
    await screen.findByText("Checking AI model…"); // /health answered
    const row = within((await screen.findByText("067c1ba0c360")).closest("tr") as HTMLElement);
    expect(row.getByLabelText<HTMLSelectElement>("AI mode for 067c1ba0c360").value).toBe("record");
  });

  it("shows a dataset before its first run (an RE2 dataset folder)", async () => {
    stubGateway({
      "/datasets": [
        { dataset: "re2-ob", cases: 1 },
        { dataset: "synth", cases: 5 },
      ],
      "/cases": {
        items: [{ case_id: "0123456789ab", dataset: "re2-ob", system: null, sources: null, runs: [] }],
        total: 1,
        limit: 50,
        offset: 0,
      },
      "/runs": [],
    });
    renderAt("/?dataset=re2-ob");
    const row = (await screen.findByText("0123456789ab")).closest("tr") as HTMLElement;
    expect(within(row).getByText("no runs yet")).toBeTruthy();
    expect(within(row).getByText("unknown")).toBeTruthy(); // system
    expect(within(row).getByText("unknown until the first run")).toBeTruthy(); // sources
    expect(screen.getByLabelText<HTMLSelectElement>("Dataset").value).toBe("re2-ob");
  });

  it("starts a run with the chosen AI mode and opens its run view", async () => {
    const calls = stubGateway();
    renderAt("/");
    const row = (await screen.findByText("067c1ba0c360")).closest("tr") as HTMLElement;
    fireEvent.change(within(row).getByLabelText("AI mode for 067c1ba0c360"), { target: { value: "record" } });
    fireEvent.click(within(row).getByRole("button", { name: "Run 067c1ba0c360" }));
    expect(await screen.findByRole("heading", { level: 2, name: `Run ${CONFIRMED}` })).toBeTruthy();
    const post = calls.find((c) => c.method === "POST");
    expect(post?.url.pathname).toBe("/api/v1/runs");
    expect(JSON.parse(post?.body ?? "null")).toEqual({
      dataset: "synth",
      case_id: "067c1ba0c360",
      ai_mode: "record",
    });
  });

  it("shows a failed cases request as an error, not as loading", async () => {
    stubGateway();
    renderAt("/?dataset=nope"); // the stub answers 404 for an unknown dataset, as the gateway does
    expect((await screen.findByRole("alert")).textContent).toContain("not_found");
    expect(screen.queryByText("Loading cases…")).toBeNull();
  });

  it("shows the list's shape while it loads, not an empty or failed list", async () => {
    stubGateway();
    const gateway = globalThis.fetch;
    vi.stubGlobal("fetch", (input: string | URL | Request, init?: RequestInit) =>
      new URL(input instanceof Request ? input.url : input.toString()).pathname === "/api/v1/cases"
        ? new Promise<Response>(() => undefined) // still on its way
        : gateway(input, init),
    );
    renderAt("/");
    expect(await screen.findByText("Loading cases…")).toBeTruthy();
    expect(document.querySelectorAll(".skeleton-row")).toHaveLength(4);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText(/no cases yet|No datasets/)).toBeNull();
  });

  it("lists a failed run the gateway reports next to the case's finished runs", async () => {
    const failed = {
      run_id: "00000000000000a1",
      dataset: "synth",
      case_id: "067c1ba0c360",
      ai_mode: "record",
      state: "failed",
      step: 7,
      step_name: "relentra",
      error: "the run failed",
    };
    stubGateway({ "/runs": [failed, ...runsSynth] });
    renderAt("/");
    const row = within((await screen.findByText("067c1ba0c360")).closest("tr") as HTMLElement);
    await row.findByRole("link", { name: `${CONFIRMED} done AI off CONFIRMED` });
    const links = row.getAllByRole("link").map((a) => a.getAttribute("href"));
    expect(links).toEqual([`/runs/${failed.run_id}`, `/runs/${CONFIRMED}`]);
    expect(row.getByRole("link", { name: `${failed.run_id} failed AI record` })).toBeTruthy();
  });
});
