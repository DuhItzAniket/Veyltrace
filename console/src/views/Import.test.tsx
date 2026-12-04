import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ImportList, ImportRejected, ImportResult } from "../../../contracts/generated/ts/api";
import { type Call, Raw, present, renderAt, stubGateway } from "../test/gateway";
import { incidentNs, rejection, sizeText } from "./Import";

const phone = vi.hoisted(() => ({ on: false }));
vi.mock("../api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api")>();
  return { ...actual, pageHasNoGateway: () => phone.on };
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  phone.on = false;
});

const CASE = "a1b2c3d4e5f6";
const RUN = "0123456789abcdef";
const RECORD = {
  case_id: CASE,
  dataset: "live",
  snapshot_id: "0123456789abcdef0123456789abcdef",
  name: "Checkout outage",
  incident_ns: 1_765_001_490_000_000_000,
  incident_given: false,
  data_start_ns: 1_765_000_290_000_000_000,
  data_end_ns: 1_765_001_490_000_000_000,
  rows: { spans: 121, metrics: 80, logs: 40, events: 0 },
  files: [{ name: "traces.jsonl", bytes: 1200, sha256: "0".repeat(64) }],
  imported_at: "2026-12-05T10:00:00Z",
} satisfies ImportResult["case"];
const EMPTY: ImportList = { max_bytes: 64 * 1024 * 1024, max_files: 20, items: [] };

function json(body: unknown, status: number): Raw {
  return new Raw(
    () => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }),
  );
}

/** The fixture gateway with `/imports` answering GET with `list` and POST with `answer`. */
function stubImports(answer: Raw, list: ImportList = EMPTY): Call[] {
  let calls: Call[] = [];
  calls = stubGateway({
    "/imports": () => (calls.at(-1)?.method === "POST" ? answer : list),
    [`/imports/${CASE}/diagnose`]: json(
      {
        run_id: RUN,
        dataset: "live",
        case_id: CASE,
        ai_mode: "off",
        state: "queued",
        step: 0,
        step_name: "ingest",
        error: null,
      },
      202,
    ),
  });
  return calls;
}

function choose(...files: File[]) {
  const input = present(document.querySelector<HTMLInputElement>('input[type="file"]'), "the file input");
  fireEvent.change(input, { target: { files } });
}

const traces = () => new File(['{"resourceSpans":[]}\n'], "traces.jsonl", { type: "application/json" });

describe("import telemetry", () => {
  it("shows what can be imported and lists the chosen files with their size", async () => {
    stubImports(json({}, 500));
    renderAt("/import");
    expect(await screen.findByRole("heading", { name: "Import telemetry" })).toBeTruthy();
    expect(screen.getByText("Example Collector configuration")).toBeTruthy();
    expect(await screen.findByText("Up to 20 files and 64.0 MB together.")).toBeTruthy();
    const button = screen.getByRole("button", { name: "Check and import" });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    choose(traces(), new File(["x"], "export.jsonl.gz"));
    const list = within(screen.getByRole("list", { name: "Chosen files" }));
    expect(list.getByText("traces.jsonl")).toBeTruthy();
    expect(list.getByText("21 bytes")).toBeTruthy();
    // A compressed file is refused before anything is sent.
    expect(screen.getByText(/export\.jsonl\.gz looks compressed or binary/)).toBeTruthy();
    expect((button as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Remove export.jsonl.gz" }));
    expect((button as HTMLButtonElement).disabled).toBe(false);
    expect(screen.getByText("No imports on this machine yet.")).toBeTruthy();
  });

  it("shows every problem of every file the server found", async () => {
    const rejected: ImportRejected = {
      error: { code: "import_invalid", message: "2 problems in bad.jsonl; nothing was imported" },
      files: [
        {
          name: "bad.jsonl",
          requests: 1,
          rows: { spans: 3, metrics: 0, logs: 0 },
          problems: [
            { line: 3, message: "line 3 is not JSON (Expecting value at column 1)" },
            {
              line: null,
              message: "the spans have no service.name, so Veyltrace cannot tell which service sent them",
            },
          ],
          more: 4,
          warnings: [],
        },
        {
          name: "good.jsonl",
          requests: 2,
          rows: { spans: 9, metrics: 0, logs: 0 },
          problems: [],
          more: 0,
          warnings: [],
        },
      ],
    };
    const calls = stubImports(json(rejected, 422));
    renderAt("/import");
    await screen.findByText("Up to 20 files and 64.0 MB together.");
    choose(new File(["{}"], "bad.jsonl"), new File(["{}"], "good.jsonl"));
    fireEvent.change(screen.getByLabelText("Incident time"), { target: { value: "2026-12-05T10:42:07" } });
    fireEvent.click(screen.getByRole("button", { name: "Check and import" }));
    expect(
      await screen.findByText("Not imported: 2 problems in bad.jsonl; nothing was imported."),
    ).toBeTruthy();
    const problems = within(screen.getByRole("list", { name: "Problems in bad.jsonl" }));
    expect(problems.getByText("line 3 is not JSON (Expecting value at column 1)")).toBeTruthy();
    expect(problems.getByText(/spans have no service\.name/)).toBeTruthy();
    expect(problems.getByText("and 4 more problems")).toBeTruthy();
    expect(screen.getByText("2 export requests: 9 spans, no metric points, no log records")).toBeTruthy();
    const sent = present(calls.find((c) => c.method === "POST" && c.url.pathname === "/api/v1/imports"));
    const body = JSON.parse(present(sent.body)) as {
      files: { name: string; content: string }[];
      incident_ns: number;
    };
    expect(body.files.map((f) => f.name)).toEqual(["bad.jsonl", "good.jsonl"]);
    expect(body.incident_ns).toBe(incidentNs("2026-12-05T10:42:07"));
  });

  it("links the new case and runs its diagnosis", async () => {
    const result: ImportResult = {
      case: RECORD,
      already_imported: false,
      rows_outside: 12,
      warnings: ["no incident time was given, so the newest data time is used"],
      files: [
        {
          name: "traces.jsonl",
          requests: 5,
          rows: { spans: 150, metrics: 0, logs: 0 },
          problems: [],
          more: 0,
          warnings: [],
        },
      ],
    };
    const calls = stubImports(json(result, 201));
    renderAt("/import");
    await screen.findByText("Up to 20 files and 64.0 MB together.");
    choose(traces());
    fireEvent.change(screen.getByLabelText("Name (optional)"), { target: { value: "Checkout outage" } });
    fireEvent.click(screen.getByRole("button", { name: "Check and import" }));
    const done = await screen.findByRole("status");
    expect(within(done).getByText(CASE)).toBeTruthy();
    expect(within(done).getByText(/newest data time is used/)).toBeTruthy();
    const link = within(done).getByRole("link", { name: "Open on the case list" });
    expect(link.getAttribute("href")).toBe("/?dataset=live");
    fireEvent.click(within(done).getByRole("button", { name: "Run diagnosis" }));
    await waitFor(() => {
      expect(
        calls.some((c) => c.method === "POST" && c.url.pathname === `/api/v1/imports/${CASE}/diagnose`),
      ).toBe(true);
    });
    const sent = present(calls.find((c) => c.method === "POST" && c.url.pathname === "/api/v1/imports"));
    expect(JSON.parse(present(sent.body))).toMatchObject({ name: "Checkout outage" });
    expect(JSON.parse(present(sent.body))).not.toHaveProperty("incident_ns");
  });

  it("tells a phone that importing is done on the computer, and lists earlier imports", async () => {
    phone.on = true;
    stubImports(json({}, 500), { ...EMPTY, items: [RECORD] });
    renderAt("/import");
    expect(await screen.findByText(/Importing is done on the computer/)).toBeTruthy();
    expect(document.querySelector('input[type="file"]')).toBeNull();
    expect(await screen.findByText("Checkout outage")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Run diagnosis on Checkout outage" })).toBeTruthy();
  });

  it("reads sizes, times and rejections plainly", () => {
    expect(sizeText(980)).toBe("980 bytes");
    expect(sizeText(12 * 1024)).toBe("12 KB");
    expect(sizeText(3.4 * 1024 * 1024)).toBe("3.4 MB");
    expect(incidentNs("")).toBeNull();
    const ns = incidentNs("2026-12-05T10:42:07");
    expect(ns !== null && ns % 1_000_000_000 === 0).toBe(true);
    expect(rejection(new Error("x"))).toBeNull();
  });

  it("is reachable from the case list", async () => {
    stubGateway();
    renderAt("/");
    const link = await screen.findByRole("link", { name: "Import telemetry" });
    expect(link.getAttribute("href")).toBe("/import");
  });
});
