// Run view sections d–i (docs/06 §5.2, §5.5) on captured gateway responses: the propagation graph
// and its table, the timeline and its marks, the incident card, the claim matrix, the proposals
// panel (AI-on fixture, scripted fake provider) and the receipt with replay.
import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Alert, Onsets, Verdict } from "../../../contracts/generated/ts/api";
import {
  AI_RECORD,
  CONFIRMED,
  NO_FAULT,
  aiEvidence,
  aiReplay,
  aiVerdict,
  confirmedAlert,
  confirmedCard,
  confirmedChanges,
  confirmedGraph,
  confirmedOnsets,
  confirmedVerdict,
  renderAt,
  stubGateway,
} from "../test/gateway";
import aiProposals from "../fixtures/synth-ai-record/proposals.json";
import { checkFor, claimKey, claimMatrix } from "./claims";
import { buildGraph, layoutShape } from "./graphModel";
import { narratorText } from "./IncidentCard";
import { traceReason } from "./Proposals";
import { REPLAY_MEANING, replayPoll } from "./Receipt";
import { annotations, choosePanels, groupMarkers, toLines } from "./timelineModel";
import { labelRows, timelineOption } from "./timelineOption";
import { readTokens } from "../tokens";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const region = async (name: string) => within(await screen.findByRole("region", { name }));
const verdict = confirmedVerdict as Verdict;
const alert = confirmedAlert as Alert;
const onsets = confirmedOnsets as Onsets;

describe("propagation graph (e)", () => {
  it("marks candidate-set members, the card path and anomalous edges, rooted at the entry", () => {
    const model = buildGraph(confirmedGraph as never, ["payment"], confirmedCard.path);
    expect(model.roots).toEqual(["frontend"]);
    expect(model.nodes.map((n) => n.id)).toEqual([...model.nodes.map((n) => n.id)].sort());
    expect(model.nodes.filter((n) => n.inSet).map((n) => n.id)).toEqual(["payment"]);
    expect(model.nodes.filter((n) => n.onPath).map((n) => n.id)).toEqual(["checkout", "frontend", "payment"]);
    expect(model.edges.filter((e) => e.onPath).map((e) => e.id)).toEqual([
      "checkout->payment",
      "frontend->checkout",
    ]);
    expect(model.edges.filter((e) => e.anomalous === true).map((e) => e.id)).toEqual([
      "checkout->payment",
      "frontend->checkout",
    ]);
  });

  it("opens on the card path from its candidate, else the candidate set, else the roots", () => {
    expect(buildGraph(confirmedGraph as never, ["payment"], confirmedCard.path).focus).toEqual([
      "payment",
      "checkout",
      "frontend",
    ]);
    // A path or set member the graph does not have is not drawn, so it is no focus either.
    expect(buildGraph(confirmedGraph as never, ["payment", "ghost"], []).focus).toEqual(["payment"]);
    expect(buildGraph(confirmedGraph as never, [], ["ghost"]).focus).toEqual(["frontend"]);
  });

  it("falls back to the nodes nobody calls when there is no entry service", () => {
    const graph = {
      nodes: [
        { node: "b", kind: "service" as const, is_entry: false, provenance: [] },
        { node: "a", kind: "service" as const, is_entry: false, provenance: [] },
      ],
      edges: [{ src: "a", dst: "b", provenance: [], calls_incident: null, weight: 1, anomalous: null }],
      paths: [],
    };
    expect(buildGraph(graph as never, [], []).roots).toEqual(["a"]);
  });

  it("draws the graph lazily and lists the same rows in the table view", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const graph = await region("Propagation graph");
    expect((await graph.findByTestId("graph-canvas")).dataset.roots).toBe("frontend");
    expect(graph.getByText("7 nodes, 6 edges, 2 anomalous; laid out from frontend.")).toBeTruthy();
    expect(
      within(graph.getByRole("list", { name: "Card path nodes" }))
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual(["payment", "checkout", "frontend"]);
    fireEvent.click(graph.getByRole("link", { name: "Table" }));
    const edges = within(await graph.findByRole("table", { name: "Edges (caller → callee)" }));
    const cells = edges
      .getAllByRole("row")
      .slice(1)
      .map((r) => [...r.children].slice(0, 4).map((c) => c.textContent));
    expect(cells).toContainEqual(["checkout", "payment", "yes", "yes"]);
    expect(cells).toContainEqual(["checkout", "cart", "no", "no"]);
    expect(cells.filter((c) => c[2] === "yes")).toHaveLength(2);
    const nodes = within(graph.getByRole("table", { name: "Nodes" }));
    expect(nodes.getByRole("rowheader", { name: "payment" }).closest("tr")?.textContent).toContain(
      "serviceno",
    );
  });

  it("says when the card has no path (NO_FAULT)", async () => {
    stubGateway();
    renderAt(`/runs/${NO_FAULT}`);
    const graph = await region("Propagation graph");
    expect(await graph.findByText("No propagation path in the card.")).toBeTruthy();
  });
});

describe("timeline (f)", () => {
  it("plots the root, the runner-up and the entry service with signals from their indicators", () => {
    const panels = choosePanels(verdict, alert, onsets);
    expect(panels.map((p) => [p.service, p.roles.join("+"), p.signals[0]])).toEqual([
      ["payment", "root", "log_error_rate"],
      ["checkout", "runner-up", "log_error_rate"],
      ["frontend", "entry service", "latency_p99"],
    ]);
  });

  it("merges a runner-up that is also the entry service into one panel", () => {
    const panels = choosePanels(aiVerdict as Verdict, alert, onsets);
    expect(panels.map((p) => [p.service, p.roles.join("+")])).toEqual([
      ["checkout", "root"],
      ["frontend", "runner-up+entry service"],
    ]);
  });

  it("names a leader of a non-CONFIRMED verdict 'leading candidate' and plots none for NO_FAULT", () => {
    const likely = { ...verdict, status: "LIKELY" } as Verdict;
    expect(choosePanels(likely, alert, onsets)[0]?.roles).toEqual(["leading candidate"]);
    const none = { ...verdict, status: "NO_FAULT", root: null } as Verdict;
    expect(choosePanels(none, alert, onsets).map((p) => p.roles.join())).toEqual(["entry service"]);
  });

  it("marks only artifact times: alert, onset, every change and the two windows", () => {
    const marks = annotations(alert, onsets, confirmedChanges as never);
    expect(marks.markers.map((m) => m.kind)).toEqual(["change", "change", "alert", "onset"]);
    expect(marks.markers.map((m) => m.id ?? "")).toEqual(["C08e7ae3860", "C942d32af46", "", ""]);
    expect(marks.bands.map((b) => [b.name, b.start_ns, b.end_ns])).toEqual([
      ["baseline", ...alert.windows.baseline],
      ["incident", ...alert.windows.incident],
    ]);
    // Alert and onset share an instant in this case: one line, one label.
    expect(groupMarkers(marks.markers).map((g) => g.kinds.join("+"))).toEqual([
      "change",
      "change",
      "alert+onset",
    ]);
  });

  it("builds an ECharts 6 option: one grid per panel, UTC, marks on each panel, labels on the top one", () => {
    const marks = annotations(alert, onsets, confirmedChanges as never);
    const rows = [
      {
        series_id: "p|p|x|logs",
        service: "p",
        component: "p",
        signal: "x",
        family: "logs",
        klass: "internal",
        source: "logs",
        unit: "1/s",
        t_ns: 2e15,
        value: 1,
      },
      {
        series_id: "p|p|x|logs",
        service: "p",
        component: "p",
        signal: "x",
        family: "logs",
        klass: "internal",
        source: "logs",
        unit: "1/s",
        t_ns: 3e15,
        value: 2,
      },
    ] as never;
    const lines = toLines(rows);
    expect(lines[0]?.points).toEqual([
      [2e9, 1],
      [3e9, 2],
    ]);
    const panel = { service: "p", roles: ["root"], signals: ["x"] };
    const option = timelineOption(
      [
        { panel, signal: "x", lines },
        { panel: { ...panel, service: "q" }, signal: "x", lines },
      ],
      marks,
      readTokens(),
      true,
    );
    expect(option.useUTC).toBe(true);
    expect(option.animation).toBe(false);
    const grids = option.grid as Record<string, unknown>[];
    expect(grids).toHaveLength(2);
    expect(grids.some((g) => "containLabel" in g)).toBe(false); // v5 option, replaced in v6
    const series = option.series as { markLine?: { data: { label: { show: boolean } }[] } }[];
    expect(series[0]?.markLine?.data).toHaveLength(3);
    expect(series[0]?.markLine?.data.every((d) => d.label.show)).toBe(true);
    expect(series[1]?.markLine?.data.every((d) => !d.label.show)).toBe(true);
  });

  it("puts close marker labels on alternate rows and prints clock-time ticks", () => {
    // Final review of #679: at 390 px "change" (00:18) and "alert · onset" (00:22) overlapped.
    expect(labelRows([0, 4, 8, 100], 100)).toEqual([0, 1, 0, 0]);
    expect(labelRows([0, 50], 100)).toEqual([0, 0]);
    const panel = { service: "p", roles: ["root"], signals: ["x"] };
    const lines = [{ seriesId: "s", name: "x", unit: null, points: [[0, 1] as [number, number]] }];
    const option = timelineOption(
      [{ panel, signal: "x", lines }],
      { bands: [], markers: [] },
      readTokens(),
      true,
    );
    const axes = option.xAxis as { axisLabel: { formatter: Record<string, string> } }[];
    expect(axes[0]?.axisLabel.formatter.year).toBe("{HH}:{mm}");
  });

  it("draws the chart lazily and lists the marks in the table view", async () => {
    const calls = stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const timeline = await region("Timeline");
    expect((await timeline.findByTestId("timeline-chart")).textContent).toBe("4 lines drawn");
    const series = calls.filter((c) => c.url.pathname.endsWith("/series")).map((c) => c.url.search);
    expect(series).toContain("?service=payment&signal=log_error_rate");
    fireEvent.click(timeline.getByRole("link", { name: "Table" }));
    const marks = within(await timeline.findByRole("table", { name: /^Marks/ }));
    expect(marks.getByRole("rowheader", { name: "cart-1 deploy change" })).toBeTruthy();
    expect(marks.getByRole("rowheader", { name: "alert (oracle)" })).toBeTruthy();
    expect(marks.getByRole("rowheader", { name: "onset (second_external)" })).toBeTruthy();
    expect(marks.getByRole("rowheader", { name: "incident window" })).toBeTruthy();
    expect(timeline.getByText(/^payment log_error_rate \(logs\): \d+ points \(root\)$/)).toBeTruthy();
  });
});

describe("incident card (h)", () => {
  it("shows the summary with cite chips, numbers linked to atoms, why-not, next steps and narrator", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const card = await region("Incident card");
    expect(card.getByText("CONFIRMED · payment · exception")).toBeTruthy();
    expect(card.getByText("Narrator:").parentElement?.textContent).toBe("Narrator: template (no LLM call)");
    const sentence = card.getByText(/^Its strongest internal signal/).closest("li");
    if (sentence === null) throw new Error("no summary sentence");
    fireEvent.click(within(sentence).getByRole("link", { name: "Cited atom Ed5c1d9ce83" }));
    expect(await screen.findByRole("dialog", { name: "Atom Ed5c1d9ce83" })).toBeTruthy();
    expect(
      card.getByRole("link", { name: "payment logs anomaly (incident): atom Ed5c1d9ce83" }).textContent,
    ).toBe("8 z");
    expect(card.getByText(/checkout showed no internal anomaly/)).toBeTruthy();
    expect(card.getAllByText("PB-EXC-01")).toHaveLength(3);
    expect(card.getByRole("button", { name: "Download card.md" })).toBeTruthy();
  });

  it("words the narrator line for the template and for a checked LLM", () => {
    expect(narratorText({ path: "template", model: null, attempts: 1, checker_failures: 0 })).toBe(
      "template, after 1 LLM attempt (0 checker failures)",
    );
    expect(narratorText({ path: "llm", model: "qwen3.5:9b", attempts: 2, checker_failures: 1 })).toBe(
      "LLM, checked by qwen3.5:9b (2 attempts, 1 checker failure)",
    );
  });
});

describe("claim matrix (d) and proposals (g)", () => {
  it("pivots claim_check atoms into predicate × candidate cells in ranked order", () => {
    const m = claimMatrix(
      aiEvidence.items as never,
      (aiVerdict as Verdict).ranked.map((r) => r.service),
    );
    expect(m.columns).toEqual(["checkout", "frontend", "recommend", "payment", "cart"]);
    expect(m.rows).toEqual([
      "change_before_onset(max_ms=1800000)",
      'edge_anomalous(callee="catalog")',
      'onset_before(other_service="frontend")',
      "silent()",
      'zscore_above(k=3, signal="cpu")',
    ]);
    expect(m.cell('zscore_above(k=3, signal="cpu")', "checkout")?.holds).toBe(true);
    expect(m.cell('onset_before(other_service="frontend")', "frontend")?.holds).toBeNull();
  });

  it("matches a claim to its atom whatever the key order or number form", () => {
    const claim = { claim_id: "P1-1", predicate: "zscore_above", args: { signal: "cpu", k: 3 }, cites: [] };
    expect(claimKey("zscore_above", { signal: "cpu", k: 3.0 })).toBe(
      claimKey("zscore_above", { k: 3, signal: "cpu" }),
    );
    expect(checkFor(claim as never, "checkout", aiEvidence.items as never)?.holds).toBe(true);
    expect(checkFor(claim as never, "nowhere", aiEvidence.items as never)).toBeUndefined();
  });

  it("says why Relentra failed, from the agent trace", async () => {
    // Final review of #679: a run whose model was unreachable showed only "proposed nothing".
    stubGateway({
      [`/runs/${AI_RECORD}/proposals`]: { ...aiProposals, status: "failed", proposals: [] },
      [`/runs/${AI_RECORD}/agent-trace`]: {
        chain_ok: true,
        lines: [
          { seq: 0, type: "state", state: "start" },
          { seq: 1, type: "state", state: "provider_error" },
        ],
      },
    });
    renderAt(`/runs/${AI_RECORD}`);
    const panel = await region("Proposals");
    expect(await panel.findByText(/^Relentra failed: the model could not be reached/)).toBeTruthy();
    expect(panel.getByText(/agent trace: provider_error/)).toBeTruthy();
    expect(traceReason([{ type: "state", state: "validated" }])).toBeUndefined();
  });

  it("shows an empty matrix and 'AI off' proposals for an AI-off run", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const matrix = await region("Claim checks");
    expect(
      await matrix.findByText("No claim_check atoms: no proposal was checked in this run."),
    ).toBeTruthy();
    const proposals = await region("Proposals");
    expect(proposals.getByText(/^AI off: no proposals/)).toBeTruthy();
  });

  it("lists each proposal with the verdict's decision, unverified rationale and claim results", async () => {
    stubGateway();
    renderAt(`/runs/${AI_RECORD}`);
    const panel = await region("Proposals");
    expect(await panel.findByText("Relentra complete · brief · 2 proposals")).toBeTruthy();
    const accepted = within(panel.getByRole("listitem", { name: "Proposal P0caab5d2" }));
    expect(accepted.getByText("accepted")).toBeTruthy();
    expect(accepted.getByText("Model rationale, not verified")).toBeTruthy();
    const zscore = accepted.getByText('zscore_above(k=3, signal="cpu")').closest("tr");
    if (zscore === null) throw new Error("no zscore claim row");
    expect(await within(zscore).findByText("holds")).toBeTruthy();
    const rejected = within(panel.getByRole("listitem", { name: "Proposal Pfba1a91d" }));
    expect(rejected.getByText("rejected: claim_false")).toBeTruthy();
    expect(panel.getByText(/fake · qwen3\.5:9b/)).toBeTruthy();
  });

  it("opens the atom behind a matrix cell", async () => {
    stubGateway();
    renderAt(`/runs/${AI_RECORD}`);
    const matrix = await region("Claim checks");
    const cell = await matrix.findByRole("link", {
      name: /^zscore_above\(k=3, signal="cpu"\) on checkout: holds/,
    });
    expect(cell.textContent).toContain("yes");
    fireEvent.click(cell);
    const atom = within(
      await screen.findByRole("dialog", { name: `Atom ${cell.getAttribute("title") ?? ""}` }),
    );
    expect(await atom.findByText("claim_check")).toBeTruthy();
  });
});

describe("receipt and replay (i)", () => {
  it("shows the receipt hashes and the AI-off trace status", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}`);
    const receipt = await region("Receipt and replay");
    expect(await receipt.findByText(confirmedVerdict.verdict_hash)).toBeTruthy();
    expect(receipt.getByText("AI off: no agent trace")).toBeTruthy();
    expect(await receipt.findByText("Not replayed since the gateway started.")).toBeTruthy();
  });

  it("shows the model hashes and an intact agent-trace chain for the AI run", async () => {
    stubGateway();
    renderAt(`/runs/${AI_RECORD}`);
    const receipt = await region("Receipt and replay");
    expect(await receipt.findByText("chain intact, 6 lines")).toBeTruthy();
    expect(
      await receipt.findByText("02d45dc1cf451ba2475ac33b301c2dd8f985abe4c182ce04a1f2f5bf0260278d"),
    ).toBeTruthy();
  });

  it("replays on request and shows the exit code, its meaning and the checks", async () => {
    const calls = stubGateway();
    renderAt(`/runs/${AI_RECORD}`);
    const receipt = await region("Receipt and replay");
    fireEvent.click(await receipt.findByRole("button", { name: "Replay" }));
    expect(await receipt.findByText("exit 0 · ok", {}, { timeout: 4000 })).toBeTruthy();
    expect(receipt.getByText(REPLAY_MEANING.ok ?? "")).toBeTruthy();
    expect(
      receipt.getByText(
        `${String(aiReplay.checks.length)} of ${String(aiReplay.checks.length)} checks passed`,
      ),
    ).toBeTruthy();
    expect(calls.some((c) => c.method === "POST" && c.url.pathname.endsWith("/replay"))).toBe(true);
  });

  // Handmade from the replay fixture: a hash mismatch naming the first divergent artifact.
  it("names the first divergent artifact of a failed replay", async () => {
    stubGateway({
      [`/runs/${AI_RECORD}/replay`]: {
        ...aiReplay,
        exit_code: 2,
        meaning: "hash_mismatch",
        first_divergence: "evidence.parquet",
        checks: [{ id: "R8", ok: false, detail: "verdict_hash differs" }],
      },
    });
    renderAt(`/runs/${AI_RECORD}`);
    const receipt = await region("Receipt and replay");
    expect(await receipt.findByText("exit 2 · hash_mismatch")).toBeTruthy();
    expect(receipt.getByText("evidence.parquet")).toBeTruthy();
    expect(receipt.getByText("0 of 1 checks passed")).toBeTruthy();
  });

  // Handmade from the replay fixture: only the card narrative changed (exit 6).
  it("shows a hash that did not reproduce and the card fields that changed", async () => {
    stubGateway({
      [`/runs/${AI_RECORD}/replay`]: {
        ...aiReplay,
        exit_code: 6,
        meaning: "narrative_mismatch",
        card_hash: { expected: "a".repeat(64), actual: "b".repeat(64) },
        card_diff: { narrative: ["summary"], deterministic: [] },
      },
    });
    renderAt(`/runs/${AI_RECORD}`);
    const receipt = await region("Receipt and replay");
    expect(await receipt.findByText("exit 6 · narrative_mismatch")).toBeTruthy();
    expect(receipt.getByText("Card hash (receipt, replay)")).toBeTruthy();
    expect(receipt.getByText("b".repeat(64))).toBeTruthy();
    expect(receipt.getByText(/narrative summary/)).toBeTruthy();
  });

  it("polls a replay only while it is queued or running", () => {
    const base = { ...aiReplay, exit_code: null, meaning: null } as never;
    expect(replayPoll({ ...(base as object), state: "queued" } as never)).toBe(2000);
    expect(replayPoll({ ...(base as object), state: "running" } as never)).toBe(2000);
    expect(replayPoll({ ...(base as object), state: "done" } as never)).toBe(false);
    expect(replayPoll(undefined)).toBe(false);
  });
});

describe("graph canvas sizing", () => {
  it("counts the breadthfirst levels and the widest one from the roots", () => {
    const model = buildGraph(confirmedGraph as never, ["payment"], confirmedCard.path);
    // frontend; catalog, checkout, recommend; cart, payment; the unreached external node joins level 0
    expect(layoutShape(model)).toEqual({ depth: 3, breadth: 3 });
  });
});
