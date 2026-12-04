// Report export (#685, ADR decision 6): the Markdown report's header of artifact values over card.md,
// downloaded in a browser and copied in the Android app, and the printable report page without the
// app header, with "Save as PDF" where there is a print dialog.
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import receipt from "../fixtures/synth-confirmed/receipt.json";
import {
  CONFIRMED,
  Raw,
  confirmedCard,
  confirmedStatus,
  confirmedVerdict,
  present,
  renderAt,
  stubGateway,
} from "../test/gateway";
import { type ReportFacts, reportMarkdown } from "./Report";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  Reflect.deleteProperty(window.navigator, "clipboard");
  Reflect.deleteProperty(URL, "createObjectURL");
  Reflect.deleteProperty(URL, "revokeObjectURL");
});

const CARD_MD = "# CONFIRMED · payment · exception\n\nRoot cause: payment.\n";
const cardMd = {
  [`/runs/${CONFIRMED}/card.md`]: new Raw(
    () => new Response(CARD_MD, { headers: { "content-type": "text/markdown; charset=utf-8" } }),
  ),
};
const P = receipt.predicate;
const DIGEST = present(receipt.subject[0]).digest.sha256;

function lend(target: object, name: string, value: unknown) {
  Object.defineProperty(target, name, { value, configurable: true });
}

/** The Android app's webview: no download handler, no share sheet. */
function inAndroidApp() {
  vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(
    "Mozilla/5.0 (Linux; Android 15; moto g35 5G Build/V1UGS35H; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/141.0.0.0 Mobile Safari/537.36",
  );
}

describe("Markdown report", () => {
  it("puts the case, run, verdict, AI mode and receipt hashes over card.md, unchanged", () => {
    const facts: ReportFacts = {
      runId: CONFIRMED,
      caseId: confirmedStatus.case_id,
      dataset: "synth",
      aiMode: "off",
      verdict: confirmedVerdict as ReportFacts["verdict"],
      receipt: receipt as ReportFacts["receipt"],
    };
    const text = reportMarkdown(facts, CARD_MD);
    const [header = "", card] = text.split("\n---\n\n");
    expect(card).toBe(CARD_MD);
    expect(header.split("\n").slice(0, 13)).toEqual([
      `# Veyltrace report: run ${CONFIRMED}`,
      "",
      `- Case: \`${confirmedStatus.case_id}\``,
      "- Dataset: synth",
      `- Run: \`${CONFIRMED}\``,
      "- Verdict: CONFIRMED",
      "- Confidence: high (set size 1)",
      "- AI mode: off",
      `- Verdict hash: \`${P.verdict_hash}\``,
      `- Card hash: \`${P.card_hash}\``,
      `- verdict.json SHA-256: \`${DIGEST}\``,
      "- Agent-trace head: none (no agent trace)",
      "",
    ]);
    // A card.md without a final newline still ends the file with one.
    expect(reportMarkdown(facts, "# card").endsWith("---\n\n# card\n")).toBe(true);
  });

  it("downloads report-<run>.md in a browser and the desktop app, with a PDF link", async () => {
    stubGateway(cardMd);
    const blobs: Blob[] = [];
    lend(URL, "createObjectURL", (blob: Blob) => {
      blobs.push(blob);
      return "blob:report";
    });
    lend(URL, "revokeObjectURL", () => undefined);
    const saved: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      saved.push(`${this.download} ${this.href}`);
    });
    renderAt(`/runs/${CONFIRMED}`);
    const group = within(await screen.findByRole("group", { name: "Export report" }));
    expect(group.getByRole("link", { name: "Open the report to save as PDF" }).getAttribute("href")).toBe(
      `/runs/${CONFIRMED}/report`,
    );
    fireEvent.click(group.getByRole("button", { name: "Download the report as Markdown" }));
    await waitFor(() => {
      expect(saved).toEqual([`report-${CONFIRMED}.md blob:report`]);
    });
    const text = await present(blobs[0]).text();
    expect(text.startsWith(`# Veyltrace report: run ${CONFIRMED}\n`)).toBe(true);
    expect(text).toContain(`- Verdict hash: \`${P.verdict_hash}\``);
    expect(text.endsWith(`---\n\n${CARD_MD}`)).toBe(true);
  });

  it("copies the report in the Android app and shows it in a sheet; no PDF there", async () => {
    inAndroidApp();
    stubGateway(cardMd);
    const writeText = vi.fn<(text: string) => Promise<void>>(() => Promise.resolve());
    lend(window.navigator, "clipboard", { writeText });
    renderAt(`/runs/${CONFIRMED}`);
    const group = within(await screen.findByRole("group", { name: "Export report" }));
    expect(group.queryByRole("link", { name: /PDF/ })).toBeNull();
    fireEvent.click(group.getByRole("button", { name: "Copy report" }));
    const sheet = within(await screen.findByRole("dialog", { name: "Report" }, { timeout: 3000 }));
    const copied = present(writeText.mock.calls[0])[0];
    expect(copied.startsWith(`# Veyltrace report: run ${CONFIRMED}\n`)).toBe(true);
    expect(copied.endsWith(CARD_MD)).toBe(true);
    expect(sheet.getByRole("status").textContent).toMatch(/^Copied to the clipboard/);
    expect(
      (await sheet.findByRole<HTMLTextAreaElement>("textbox", { name: `report-${CONFIRMED}.md` })).value,
    ).toBe(copied);
  });
});

describe("printable report", () => {
  it("lays out the run without the app header and prints on Save as PDF", async () => {
    stubGateway();
    const print = vi.fn();
    lend(window, "print", print);
    renderAt(`/runs/${CONFIRMED}/report`);
    const report = within(await screen.findByRole("article", { name: `Run ${CONFIRMED}` }));
    expect(screen.queryByRole("banner")).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Main" })).toBeNull();
    await report.findByRole("heading", { name: "Verdict" });
    expect(report.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Verdict",
      "Next steps",
      "Candidates",
      "Evidence summary",
      "Timeline",
      "Propagation",
      "Receipt",
    ]);
    expect(report.getByText(confirmedCard.title)).toBeTruthy();
    expect(report.getByText(`Card path: ${confirmedCard.path.join(" → ")}`)).toBeTruthy();
    const calls = within(await report.findByRole("table", { name: "Anomalous calls" }));
    expect(calls.getAllByRole("row")).toHaveLength(3); // the header and the two anomalous calls
    expect(report.getByRole("table", { name: "Card timeline (UTC)" })).toBeTruthy();
    expect(await report.findByText(P.verdict_hash)).toBeTruthy();
    expect(report.getByText(DIGEST)).toBeTruthy();
    const save = report.getByRole("button", { name: "Save as PDF" });
    await waitFor(() => {
      expect((save as HTMLButtonElement).disabled).toBe(false);
    });
    fireEvent.click(save);
    expect(print).toHaveBeenCalledTimes(1);
    expect(report.getByRole("link", { name: "← Back to the run" }).getAttribute("href")).toBe(
      `/runs/${CONFIRMED}`,
    );
  });

  it("offers no Save as PDF in the phone apps", async () => {
    inAndroidApp();
    stubGateway();
    renderAt(`/runs/${CONFIRMED}/report`);
    const report = within(await screen.findByRole("article", { name: `Run ${CONFIRMED}` }));
    await report.findByRole("heading", { name: "Verdict" });
    expect(report.queryByRole("button", { name: "Save as PDF" })).toBeNull();
  });

  it("has its own <h1> and keeps the offline banner in view above the report", async () => {
    // Before: the hidden app header took the page's only <h1> and the offline banner with it.
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")));
    renderAt(`/runs/${CONFIRMED}/report`);
    expect(screen.getByRole("heading", { level: 1, name: "Veyltrace report" })).toBeTruthy();
    expect(screen.queryByRole("banner")).toBeNull();
    await waitFor(() => {
      expect(document.querySelector(".offline-text")?.textContent).toBe(
        "Can't reach your Veyltrace server. Retrying…",
      );
    });
    const banner = present(document.querySelector(".offline"), "the offline banner");
    expect(banner.closest("[hidden]")).toBeNull();
  });

  it("fills in once an unfinished run finishes", async () => {
    // Before: the run's status was asked once, so the page said "not finished" until a reload.
    let state = "running";
    stubGateway({
      [`/runs/${CONFIRMED}`]: () => ({ ...confirmedStatus, state, step: state === "done" ? 13 : 4 }),
    });
    renderAt(`/runs/${CONFIRMED}/report`);
    expect(
      await screen.findByText("This run has not finished (running), so it has no report yet."),
    ).toBeTruthy();
    state = "done";
    const report = within(await screen.findByRole("article", { name: `Run ${CONFIRMED}` }));
    expect(await report.findByRole("heading", { name: "Verdict" }, { timeout: 5000 })).toBeTruthy();
    expect(screen.queryByText(/has not finished/)).toBeNull();
  });

  it("brings the header back on the run page", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}/report`);
    fireEvent.click(await screen.findByRole("link", { name: "← Back to the run" }));
    expect(await screen.findByRole("banner")).toBeTruthy();
  });
});
