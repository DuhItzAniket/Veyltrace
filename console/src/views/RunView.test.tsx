import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ConfigLock, JsonValue } from "../../../contracts/generated/ts";
import type { RunStatus, Verdict } from "../../../contracts/generated/ts/api";
import caseFixture from "../fixtures/synth-confirmed/case.json";
import { ApiError } from "../api";
import {
  CONFIRMED,
  INCONCLUSIVE,
  NO_FAULT,
  Raw,
  confirmedConfigLock,
  confirmedEvidence,
  confirmedRunManifest,
  confirmedStatus,
  confirmedVerdict,
  renderAt,
  stubGateway,
} from "../test/gateway";
import { candidateFirst } from "./Evidence";
import { pollInterval } from "./RunView";
import { mandatoryTrials, rootName } from "./Verdict";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const banner = async () => within(await screen.findByRole("region", { name: "Verdict" }));

/** The value of one fact in the banner's definition list. */
function fact(
  region: { getByText: (text: string, options: { selector: string }) => HTMLElement },
  term: string,
) {
  const dt = region.getByText(term, { selector: "dt" });
  return dt.nextElementSibling?.textContent ?? "";
}

describe("run view: status banner", () => {
  it("shows a CONFIRMED verdict with level, set, trials, AI mode and alert protocol", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const b = await banner();
    expect(b.getByText("CONFIRMED")).toBeTruthy();
    expect(b.getByText("Root cause: payment (exception, logs)")).toBeTruthy();
    // v1.0 W-05: a fault class equal to its indicator is said once.
    const root = { ...confirmedVerdict.root, fault_class: "cpu", indicator: "cpu", service: "checkout" };
    expect(rootName(root as never)).toBe("checkout (cpu)");
    expect(fact(b, "Confidence")).toBe("high");
    expect(fact(b, "Set size")).toBe("1");
    expect(fact(b, "AI mode")).toBe("AI off");
    expect(fact(b, "Alert protocol")).toBe("oracle");
    // Mandatory set from the run's config.lock.json: causentra.mandatory = [T1, T2, T3, T4].
    expect(
      await b.findByText("4 of 4 mandatory trials passed for payment (all of T1, T2, T3, T4)"),
    ).toBeTruthy();
    expect(b.getByRole("link", { name: "0.752427184" }).getAttribute("href")).toBe("#def-margin");
  });

  it("reads INCONCLUSIVE as no single root cause, with the leader unconfirmed and the asks", async () => {
    stubGateway();
    renderAt(`/runs/${INCONCLUSIVE}`);
    const b = await banner();
    expect(b.getByText("INCONCLUSIVE")).toBeTruthy();
    expect(b.getByText("No single root cause established")).toBeTruthy();
    expect(b.getByText("frontend: leading candidate, not confirmed")).toBeTruthy();
    expect(b.getByText(/mandatory trial T1 failed: no_internal_anomaly/)).toBeTruthy();
    const graph = within(screen.getByRole("region", { name: "Propagation graph" }));
    expect(await graph.findByText("From the leading candidate, not confirmed")).toBeTruthy();
  });

  it("reads NO_FAULT with an empty candidate set shown as empty", async () => {
    stubGateway();
    renderAt(`/runs/${NO_FAULT}`);
    const b = await banner();
    expect(b.getByText("NO_FAULT")).toBeTruthy();
    expect(b.getByText("No fault detected; the candidate set is empty")).toBeTruthy();
    const set = within(screen.getByRole("region", { name: "Candidate set" }));
    expect(set.getByText("empty")).toBeTruthy();
    expect(await screen.findByText("No propagation path in the card.")).toBeTruthy();
    expect(b.queryByText(/trials passed/)).toBeNull();
  });

  // Handmade from the CONFIRMED fixture (no synth case yields these): LIKELY, and a margin just
  // under c_high = 0.30 that rounding to 4 digits would show as 0.3.
  it("reads LIKELY as not confirmed and shows the margin at its stored precision", async () => {
    stubGateway({
      [`/runs/${CONFIRMED}/verdict`]: {
        ...confirmedVerdict,
        status: "LIKELY",
        confidence: { ...confirmedVerdict.confidence, level: "medium", margin: 0.29996 },
      },
    });
    renderAt(`/runs/${CONFIRMED}`);
    const b = await banner();
    expect(b.getByText("LIKELY")).toBeTruthy();
    expect(b.getByText("Likely root cause, not confirmed: payment (exception, logs)")).toBeTruthy();
    expect(b.getByRole("link", { name: "0.29996" })).toBeTruthy();
    expect(b.queryByRole("link", { name: "0.3" })).toBeNull();
  });

  // Handmade: an INCONCLUSIVE verdict with no leader (root null).
  it("reads INCONCLUSIVE without a leader and names no candidate", async () => {
    stubGateway({
      [`/runs/${CONFIRMED}/verdict`]: {
        ...confirmedVerdict,
        status: "INCONCLUSIVE",
        root: null,
        confidence: { ...confirmedVerdict.confidence, level: "none" },
      },
    });
    renderAt(`/runs/${CONFIRMED}`);
    const b = await banner();
    expect(b.getByText("No single root cause established")).toBeTruthy();
    expect(b.queryByText(/leading candidate/)).toBeNull();
    expect(b.queryByText(/trials passed/)).toBeNull();
  });

  it("announces progress while the run is still running", async () => {
    stubGateway({
      [`/runs/${CONFIRMED}`]: { ...confirmedStatus, state: "running", step: 4, step_name: "causync" },
    });
    renderAt(`/runs/${CONFIRMED}`);
    const status = await screen.findByRole("status");
    expect(status.textContent).toBe("Running step 5 of 14 (causync)");
    expect(screen.queryByRole("region", { name: "Verdict" })).toBeNull();
    const steps = within(screen.getByRole("list", { name: "Pipeline steps" })).getAllByRole("listitem");
    expect(steps).toHaveLength(14);
    expect(steps.map((li) => li.className)).toEqual([
      ...Array<string>(4).fill("done"),
      "current",
      ...Array<string>(9).fill("pending"),
    ]);
    expect(steps[4]?.textContent).toContain("causync");
  });

  it("names the case of a finished run and stops announcing progress", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    await screen.findByRole("region", { name: "Verdict" });
    expect(screen.getByText(/^Case/, { selector: "p" }).textContent).toBe("Case 067c1ba0c360 of synth");
    expect(screen.queryByRole("status")).toBeNull();
  });
});

describe("run view: candidate set", () => {
  it("states the uncalibrated set and lists its members with V and nonconformity", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const set = within(await screen.findByRole("region", { name: "Candidate set" }));
    expect(set.getByText("Uncalibrated: set = top candidate only; no coverage guarantee")).toBeTruthy();
    expect(set.getByText(/payment/).textContent).toBe("payment · V 0.9 · nonconformity 0");
  });

  it("states the conformal guarantee of a calibrated set, with a null q̂ as ∞", async () => {
    stubGateway({
      [`/runs/${CONFIRMED}/verdict`]: {
        ...confirmedVerdict,
        calibration: { family: "handmade-family", sha256: "0".repeat(64) },
        confidence: { ...confirmedVerdict.confidence, q_hat: null },
      },
    });
    renderAt(`/runs/${CONFIRMED}`);
    const set = within(await screen.findByRole("region", { name: "Candidate set" }));
    const line = set.getByText(/^Split-conformal set at α =/);
    expect(line.textContent).toContain("α = 0.1 (q̂ = ∞): contains the true root in ≥ 1 − α");
    expect(within(line).getByRole("link", { name: "∞" }).getAttribute("href")).toBe("#def-q_hat");
  });
});

describe("run view: ranked table and trial drawer", () => {
  it("ranks every pool candidate with one text badge per trial", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const table = within(await screen.findByRole("table", { name: "Ranked candidates" }));
    const rows = table.getAllByRole("row").slice(1);
    expect(rows.map((r) => r.querySelector("th")?.textContent)).toEqual([
      "payment",
      "checkout",
      "frontend",
      "cart/cart-1",
      "recommend",
    ]);
    const [top] = rows;
    if (top === undefined) throw new Error("no ranked rows");
    const first = within(top);
    expect(first.getByRole("button", { name: "T1 pass" })).toBeTruthy();
    expect(first.getByRole("button", { name: "T6 fail" })).toBeTruthy();
    expect(first.getByRole("button", { name: "T5 untestable" })).toBeTruthy();
    expect(first.getByText("slate")).toBeTruthy();
    expect(top.querySelector("td")?.textContent).toBe("1");
  });

  // Handmade from the CONFIRMED fixture: the same service ranked twice (two components).
  it("opens the trial of the clicked row when a service is ranked twice", async () => {
    const [r1, r2, ...rest] = confirmedVerdict.ranked;
    if (r1 === undefined || r2 === undefined) throw new Error("fixture has fewer than 2 ranked rows");
    stubGateway({
      [`/runs/${CONFIRMED}/verdict`]: {
        ...confirmedVerdict,
        ranked: [r1, { ...r2, service: "payment", component: "payment-2" }, ...rest],
      },
    });
    renderAt(`/runs/${CONFIRMED}`);
    const table = within(await screen.findByRole("table", { name: "Ranked candidates" }));
    const [secondT1] = table.getAllByRole("button", { name: "T1 fail" });
    if (secondT1 === undefined) throw new Error("no failed T1 badge");
    fireEvent.click(secondT1);
    const trial = within(await screen.findByRole("dialog", { name: "Trial T1 of payment/payment-2" }));
    expect(
      trial.getByText("fail: a callee is as anomalous and started no later (payment) (explained_by_callee)"),
    ).toBeTruthy();
    expect(trial.getByText(/^Origin: the candidate has its own anomaly/)).toBeTruthy();
  });

  it("names a service ranked twice once in the evidence candidate filter", async () => {
    const [r1, r2, ...rest] = confirmedVerdict.ranked;
    if (r1 === undefined || r2 === undefined) throw new Error("fixture has fewer than 2 ranked rows");
    stubGateway({
      [`/runs/${CONFIRMED}/verdict`]: {
        ...confirmedVerdict,
        ranked: [r1, { ...r2, service: r1.service, component: `${r1.service}-2` }, ...rest],
      },
    });
    renderAt(`/runs/${CONFIRMED}`);
    const region = within(await screen.findByRole("region", { name: "Evidence" }));
    const options = within(region.getByLabelText("Candidate"))
      .getAllByRole("option")
      .map((o) => o.textContent);
    expect(options.filter((o) => o === r1.service)).toHaveLength(1);
    expect(new Set(options).size).toBe(options.length);
  });

  it("opens a trial's reason and atoms, and an atom link shows the evidence row", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const table = within(await screen.findByRole("table", { name: "Ranked candidates" }));
    const [checkoutT1] = table.getAllByRole("button", { name: "T1 fail" });
    if (checkoutT1 === undefined) throw new Error("no failed T1 badge");
    fireEvent.click(checkoutT1);
    const trial = within(await screen.findByRole("dialog", { name: "Trial T1 of checkout" }));
    expect(
      trial.getByText("fail: a callee is as anomalous and started no later (payment) (explained_by_callee)"),
    ).toBeTruthy();
    expect(trial.getByText(/^Origin: the candidate has its own anomaly/)).toBeTruthy();
    fireEvent.click(trial.getByRole("link", { name: "Ed5c1d9ce83" }));
    const atom = within(await screen.findByRole("dialog", { name: "Atom Ed5c1d9ce83" }));
    expect(await atom.findByText("internal_anomaly")).toBeTruthy();
    expect(atom.getByText("8 z")).toBeTruthy();
    expect(atom.getByText("payment|payment|log_error_rate|logs")).toBeTruthy();
  });

  it("keeps focus in the trial dialog and returns it to the badge on Escape", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const table = within(await screen.findByRole("table", { name: "Ranked candidates" }));
    const [badge] = table.getAllByRole("button", { name: "T1 fail" });
    if (badge === undefined) throw new Error("no failed T1 badge");
    badge.focus();
    fireEvent.click(badge);
    const dialog = await screen.findByRole("dialog", { name: "Trial T1 of checkout" });
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    const close = within(dialog).getByRole("button", { name: "Close" });
    within(dialog).getAllByRole("link").at(-1)?.focus();
    fireEvent.keyDown(window, { key: "Tab" });
    expect(document.activeElement).toBe(close);
    fireEvent.keyDown(window, { key: "Tab", shiftKey: true });
    expect(dialog.contains(document.activeElement)).toBe(true);
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Trial T1 of checkout" })).toBeNull();
    });
    expect(document.activeElement).toBe(badge);
  });
});

describe("run view: evidence table", () => {
  it("opens with the candidate set first, then the ranked services, in the browser only", async () => {
    // v1.0 W-22: atom-id order opened on `cart`, which is not in the candidate set ({payment}).
    const calls = stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const region = within(await screen.findByRole("region", { name: "Evidence" }));
    expect(await region.findByText("235 atoms, showing 1–50")).toBeTruthy();
    expect(region.getByText("Candidate set first, then the other services by rank.")).toBeTruthy();
    const rows = within(region.getByRole("table")).getAllByRole("row").slice(1);
    const candidates = rows.map((r) => r.querySelectorAll("td")[0]?.textContent);
    // payment's 40 atoms, then checkout (ranked second).
    expect(candidates.slice(0, 40).every((c) => c === "payment")).toBe(true);
    expect(candidates.slice(40).every((c) => c === "checkout")).toBe(true);
    // One request for the whole evidence, no `candidate` sent: the order is display only.
    // (The claim matrix asks for origin=claim_check on its own.)
    const asked = calls.filter(
      (c) => c.url.pathname.endsWith("/evidence") && !c.url.searchParams.has("origin"),
    );
    expect(asked).toHaveLength(1);
    expect(asked[0]?.url.searchParams.get("limit")).toBe("1000");
    expect(asked[0]?.url.searchParams.has("candidate")).toBe(false);
  });

  it("keeps the gateway's atom order and pages when a run has too many atoms to reorder", async () => {
    const calls = stubGateway({
      [`/runs/${CONFIRMED}/evidence`]: (url: URL) => ({
        items: [],
        total: 5000,
        limit: Number(url.searchParams.get("limit")),
        offset: Number(url.searchParams.get("offset")),
      }),
    });
    renderAt(`/runs/${CONFIRMED}`);
    const region = within(await screen.findByRole("region", { name: "Evidence" }));
    await waitFor(() => {
      expect(
        calls.some((c) => c.url.pathname.endsWith("/evidence") && c.url.searchParams.get("limit") === "50"),
      ).toBe(true);
    });
    expect(await region.findByText("5000 atoms")).toBeTruthy();
  });

  it("says the gateway's page limit, not too many atoms, when it refuses a page of 1,000", async () => {
    // A gateway with a lower api.page_limit_max answers 422 for limit=1000, whatever the run's size.
    const refused = new Raw(
      () =>
        new Response(
          JSON.stringify({ error: { code: "validation_error", message: "limit is above 200." } }),
          { status: 422, headers: { "content-type": "application/json" } },
        ),
    );
    const calls = stubGateway({
      [`/runs/${CONFIRMED}/evidence`]: (url: URL) => {
        const limit = Number(url.searchParams.get("limit"));
        const offset = Number(url.searchParams.get("offset"));
        if (limit > 200) return refused;
        const items = confirmedEvidence.items.slice(offset, offset + limit);
        return { items, total: confirmedEvidence.items.length, limit, offset };
      },
    });
    renderAt(`/runs/${CONFIRMED}`);
    const region = within(await screen.findByRole("region", { name: "Evidence" }));
    expect(await region.findByText("235 atoms, showing 1–50")).toBeTruthy();
    expect(
      region.getByText(
        "In atom order: this gateway's page limit is too low to put the candidate set first. Choose a candidate to see its atoms.",
      ),
    ).toBeTruthy();
    expect(region.queryByText(/too many atoms/)).toBeNull();
    expect(
      calls.some((c) => c.url.pathname.endsWith("/evidence") && c.url.searchParams.get("limit") === "50"),
    ).toBe(true);
  });

  it("orders rows by a service list, stable within each service", () => {
    const row = (atom_id: string, candidate: string) => ({ atom_id, candidate }) as never;
    const ordered = candidateFirst(
      [
        row("E1", "cart"),
        row("E2", "payment"),
        row("E3", "zeta"),
        row("E4", "payment"),
        row("E5", "checkout"),
      ],
      ["payment", "checkout"],
    );
    expect(ordered.map((r) => r.atom_id)).toEqual(["E2", "E4", "E5", "E1", "E3"]);
  });

  it("pages all atoms and filters them by candidate on the server", async () => {
    const calls = stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const region = within(await screen.findByRole("region", { name: "Evidence" }));
    expect(await region.findByText("235 atoms, showing 1–50")).toBeTruthy();
    fireEvent.change(region.getByLabelText("Candidate"), { target: { value: "payment" } });
    expect(await region.findByText("40 atoms, showing 1–40")).toBeTruthy();
    const last = calls.filter((c) => c.url.pathname.endsWith("/evidence")).at(-1);
    expect(last?.url.searchParams.get("candidate")).toBe("payment");
    const rows = within(region.getByRole("table")).getAllByRole("row").slice(1);
    expect(rows.every((r) => r.textContent.includes("payment"))).toBe(true);
  });

  it("moves to the next page", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const region = within(await screen.findByRole("region", { name: "Evidence" }));
    await region.findByText("235 atoms, showing 1–50");
    fireEvent.click(region.getByRole("button", { name: "Next page" }));
    expect(await region.findByText("235 atoms, showing 51–100")).toBeTruthy();
  });

  it("opens the atom drawer from an atom link with the row and its refs", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}?ev_candidate=payment&ev_kind=internal_anomaly`);
    const region = within(await screen.findByRole("region", { name: "Evidence" }));
    fireEvent.click(await region.findByRole("link", { name: "Ed5c1d9ce83" }));
    const atom = within(await screen.findByRole("dialog", { name: "Atom Ed5c1d9ce83" }));
    expect(await atom.findByText("internal_anomaly")).toBeTruthy();
    expect(atom.getByText("8 z")).toBeTruthy();
    expect(atom.getByText("payment|payment|log_error_rate|logs")).toBeTruthy();
  });
});

describe("run view: status polling", () => {
  const status = (state: RunStatus["state"]) => ({ ...confirmedStatus, state }) as RunStatus;

  it("polls while the run is queued or running and stops when it ended", () => {
    expect(pollInterval(undefined, null)).toBe(2000);
    expect(pollInterval(status("queued"), null)).toBe(2000);
    expect(pollInterval(status("running"), null)).toBe(2000);
    expect(pollInterval(status("done"), null)).toBe(false);
    expect(pollInterval(status("failed"), null)).toBe(false);
  });

  it("stops polling a run the gateway does not know, and keeps polling through other errors", async () => {
    expect(pollInterval(undefined, new ApiError(404, "run_not_found", "no run"))).toBe(false);
    expect(pollInterval(status("running"), new ApiError(503, "http_error", "HTTP 503"))).toBe(2000);
    expect(pollInterval(undefined, new TypeError("Failed to fetch"))).toBe(2000);
    stubGateway();
    renderAt("/runs/0123456789abcdef");
    expect((await screen.findByRole("alert")).textContent).toContain("not_found");
  });
});

describe("run view: mandatory trials, AI provenance and telemetry", () => {
  const lock = confirmedConfigLock as unknown as ConfigLock;
  const [top] = confirmedVerdict.ranked;
  if (top === undefined) throw new Error("fixture has no ranked rows");
  const row = top as Verdict["ranked"][number];

  it("takes the mandatory set from the locked config, adds T10 for a proposal, drops disabled trials", () => {
    expect(mandatoryTrials(lock, row)).toEqual(["T1", "T2", "T3", "T4"]);
    expect(mandatoryTrials(lock, { ...row, origin: "proposal" })).toEqual(["T1", "T2", "T3", "T4", "T10"]);
    const causentra = lock.sections.causentra ?? {};
    const trials = causentra.trials as Record<string, JsonValue>;
    const disabled: ConfigLock = {
      ...lock,
      sections: { ...lock.sections, causentra: { ...causentra, trials: { ...trials, disabled: ["T2"] } } },
    };
    expect(mandatoryTrials(disabled, row)).toEqual(["T1", "T3", "T4"]);
  });

  it("falls back to all trials when the run's locked config does not load", async () => {
    stubGateway({
      [`/runs/${CONFIRMED}/config-lock`]: new Raw(
        () =>
          new Response(JSON.stringify({ error: { code: "run_not_found", message: "no route" } }), {
            status: 404,
          }),
      ),
    });
    renderAt(`/runs/${CONFIRMED}`);
    const b = await banner();
    expect(await b.findByText(/^6 of 8 trials passed for payment \(all trials run/)).toBeTruthy();
  });

  it("states AI off and the case's sources", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const ai = within(await screen.findByRole("region", { name: "AI provenance" }));
    expect(
      await ai.findByText("AI off: no model ran; every candidate comes from the statistical slate."),
    ).toBeTruthy();
    const telemetry = within(screen.getByRole("region", { name: "Telemetry" }));
    expect(await telemetry.findByText("system other")).toBeTruthy();
    expect(telemetry.getAllByRole("listitem")).toHaveLength(4);
    expect(telemetry.queryByText(/missing/)).toBeNull();
  });

  // Handmade from the CONFIRMED fixture: an AI replay run with a proposal candidate and a rejection.
  it("shows the model, GGUF hash, cassette replay, proposal candidates and rejected proposals", async () => {
    const [r1, ...rest] = confirmedVerdict.ranked;
    if (r1 === undefined) throw new Error("fixture has no ranked rows");
    stubGateway({
      [`/runs/${CONFIRMED}`]: { ...confirmedStatus, ai_mode: "replay" },
      [`/runs/${CONFIRMED}/run-manifest`]: {
        ...confirmedRunManifest,
        ai: {
          mode: "replay",
          provider: "ollama",
          model: "qwen3.5:9b",
          gguf_sha256: "a".repeat(64),
          cassette_sha256: "b".repeat(64),
          prompt_sha256: null,
          schema_sha256: null,
        },
      },
      [`/runs/${CONFIRMED}/verdict`]: {
        ...confirmedVerdict,
        ranked: [{ ...r1, origin: "proposal" }, ...rest],
        proposals_accepted: ["P1"],
        proposals_rejected: [{ proposal_id: "P2", reason: "claim_false" }],
      },
    });
    renderAt(`/runs/${CONFIRMED}`);
    const ai = within(await screen.findByRole("region", { name: "AI provenance" }));
    expect(await ai.findByText(/^Replayed from cassette/)).toBeTruthy();
    expect(ai.getByText("qwen3.5:9b")).toBeTruthy();
    expect(ai.getAllByTitle("a".repeat(64))[0]?.textContent).toBe(`${"a".repeat(12)}…`);
    expect(ai.getByText("P2").parentElement?.textContent).toBe("P2: claim_false");
    expect(ai.getByText("payment")).toBeTruthy();
    const b = await banner();
    expect(await b.findByText("4 of 5 mandatory trials passed for payment (T10 not run)")).toBeTruthy();
  });

  it("shows parts still loading as loading, never as not loaded", async () => {
    // Final review of the v1.0 trial: "The run manifest did not load" flashed before every run page.
    stubGateway();
    const gateway = globalThis.fetch;
    const slow = /\/(run-manifest|config-lock)$|\/cases\/synth\//;
    vi.stubGlobal("fetch", (input: string | URL | Request, init?: RequestInit) =>
      slow.test(new URL(input instanceof Request ? input.url : input.toString()).pathname)
        ? new Promise<Response>(() => undefined) // still on its way
        : gateway(input, init),
    );
    renderAt(`/runs/${CONFIRMED}`);
    const b = await banner();
    expect(b.getByText("Counting the mandatory trials…")).toBeTruthy();
    expect(b.queryByText(/trials passed/)).toBeNull();
    expect(screen.getByText("Loading the AI provenance…")).toBeTruthy();
    expect(screen.getByText("Loading the telemetry sources…")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/did not load|not loaded|could not be read/);
  });

  it("says a manifest could not be read only once the gateway said so", async () => {
    const missing = new Raw(
      () =>
        new Response(JSON.stringify({ error: { code: "artifact_missing", message: "no run manifest" } }), {
          status: 404,
          headers: { "content-type": "application/json" },
        }),
    );
    stubGateway({ [`/runs/${CONFIRMED}/run-manifest`]: missing });
    renderAt(`/runs/${CONFIRMED}`);
    const ai = within(await screen.findByRole("region", { name: "AI provenance" }));
    expect(
      await ai.findByText("The run manifest could not be read, so the model details are not shown."),
    ).toBeTruthy();
  });

  it("never shows the alert hint of the case manifest", async () => {
    stubGateway({
      "/cases/synth/067c1ba0c360": { ...caseFixture, t_alert_hint_ns: 1767226920000000000 },
    });
    renderAt(`/runs/${CONFIRMED}`);
    await screen.findByText("system other");
    expect(document.body.textContent).not.toContain("1767226920000000000");
  });
});
