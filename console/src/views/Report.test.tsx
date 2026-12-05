// Report export (#685, ADR decision 6): the Markdown report's header of artifact values over card.md,
// downloaded in a browser and copied in the Android app, and the printable report page without the
// app header, with "Save as PDF" where there is a print dialog.
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import aiRecordProposals from "../fixtures/synth-ai-record/proposals.json";
import aiRecordReceipt from "../fixtures/synth-ai-record/receipt.json";
import aiRecordVerdict from "../fixtures/synth-ai-record/verdict.json";
import receipt from "../fixtures/synth-confirmed/receipt.json";
import inconclusiveReceipt from "../fixtures/synth-inconclusive/receipt.json";
import inconclusiveVerdict from "../fixtures/synth-inconclusive/verdict.json";
import noFaultReceipt from "../fixtures/synth-no-fault/receipt.json";
import noFaultVerdict from "../fixtures/synth-no-fault/verdict.json";
import {
  AI_RECORD,
  CONFIRMED,
  INCONCLUSIVE,
  NO_FAULT,
  Raw,
  confirmedCard,
  confirmedStatus,
  confirmedVerdict,
  present,
  renderAt,
  stubGateway,
} from "../test/gateway";
import { RATIONALE_LABEL } from "./Proposals";
import { type ReportFacts, reportMarkdown } from "./Report";
import { UNCALIBRATED_TEXT } from "./Verdict";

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
const CALIBRATION = `Calibration: ${UNCALIBRATED_TEXT}`;
const T5_UNTESTABLE = "T5 untestable: there is no latency increase to account for (no_latency_increase)";

/** The facts of a fixture run with AI off. */
function offFacts(runId: string, verdict: unknown, r: unknown): ReportFacts {
  return {
    runId,
    caseId: (verdict as ReportFacts["verdict"]).case_id,
    dataset: "synth",
    aiMode: "off",
    verdict: verdict as ReportFacts["verdict"],
    receipt: r as ReportFacts["receipt"],
    proposals: null,
    claimChecks: [],
  };
}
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
  it("puts the case, run, verdict, its caveats, AI mode and receipt hashes over card.md, unchanged", () => {
    const facts = offFacts(CONFIRMED, confirmedVerdict, receipt);
    expect(facts.caseId).toBe(confirmedStatus.case_id);
    const text = reportMarkdown(facts, CARD_MD);
    const [header = "", card] = text.split("\n---\n\n");
    expect(card).toBe(CARD_MD);
    const lines = header.split("\n");
    expect(lines.slice(0, 19)).toEqual([
      `# Veyltrace report: run ${CONFIRMED}`,
      "",
      `- Case: \`${confirmedStatus.case_id}\``,
      "- Dataset: synth",
      `- Run: \`${CONFIRMED}\``,
      "- Verdict: CONFIRMED",
      "- Finding: Root cause: payment (exception, logs)",
      "- Confidence: high (set size 1)",
      "- Candidate set: payment (V 0.9, nonconformity 0)",
      // The run page's caveat for a set with no calibration behind it (Verdict.tsx CandidateSet).
      `- ${CALIBRATION}`,
      "- AI mode: off",
      `- Verdict hash: \`${P.verdict_hash}\``,
      `- Card hash: \`${P.card_hash}\``,
      `- verdict.json SHA-256: \`${DIGEST}\``,
      "- Agent-trace head: none (no agent trace)",
      "",
      "## Trials",
      "",
      "Each ranked candidate's trials as verdict.json records them: pass, fail or untestable.",
    ]);
    // Every trial that did not pass is named with its result and reason, untestable ones included.
    expect(lines).toContain(
      `1. payment (origin slate): 6 of 8 passed; not passed: ${T5_UNTESTABLE}; T6 fail: no change on it came shortly before the onset (no_recent_change)`,
    );
    expect(lines.filter((l) => /^\d+\. /.test(l))).toHaveLength(confirmedVerdict.ranked.length);
    expect(text).not.toContain("## AI proposals");
    // A card.md without a final newline still ends the file with one.
    expect(reportMarkdown(facts, "# card").endsWith("---\n\n# card\n")).toBe(true);
  });

  it("says INCONCLUSIVE in the run page's words and names no root cause", () => {
    const [text = ""] = reportMarkdown(
      offFacts(INCONCLUSIVE, inconclusiveVerdict, inconclusiveReceipt),
      CARD_MD,
    ).split("\n---\n\n");
    expect(text).toContain("- Verdict: INCONCLUSIVE\n");
    expect(text).toContain(
      "- Finding: No single root cause established; frontend: leading candidate, not confirmed\n",
    );
    expect(text).toContain("- Confidence: low (set size 1)\n");
    expect(text).toContain(`- ${CALIBRATION}\n`);
    expect(text).toContain("T8 untestable: the test could not run for it (intervention_unavailable)");
    expect(text).not.toContain("Root cause:"); // the header; card.md below is the run's own
  });

  it("says NO_FAULT with an empty candidate set and invents no candidate", () => {
    const [text = ""] = reportMarkdown(offFacts(NO_FAULT, noFaultVerdict, noFaultReceipt), CARD_MD).split(
      "\n---\n\n",
    );
    expect(text).toContain("- Verdict: NO_FAULT\n");
    expect(text).toContain("- Finding: No fault detected; the candidate set is empty\n");
    expect(text).toContain("- Confidence: none (set size 0)\n");
    expect(text).toContain("- Candidate set: empty\n");
    expect(text).toContain(`- ${CALIBRATION}\n`);
    expect(text).toContain("T3 untestable: no entry service is anomalous (no_anomalous_entry)");
    expect(text).not.toContain("Root cause:"); // the header; card.md below is the run's own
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

  it("marks an AI run's proposals as not verified, with the verdict's decision and each claim's check", async () => {
    stubGateway({
      [`/runs/${AI_RECORD}/card.md`]: new Raw(
        () => new Response(CARD_MD, { headers: { "content-type": "text/markdown; charset=utf-8" } }),
      ),
    });
    const blobs: Blob[] = [];
    lend(URL, "createObjectURL", (blob: Blob) => {
      blobs.push(blob);
      return "blob:report";
    });
    lend(URL, "revokeObjectURL", () => undefined);
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    renderAt(`/runs/${AI_RECORD}`);
    const group = within(await screen.findByRole("group", { name: "Export report" }));
    fireEvent.click(group.getByRole("button", { name: "Download the report as Markdown" }));
    await waitFor(() => {
      expect(blobs).toHaveLength(1);
    });
    const lines = (await present(blobs[0]).text()).split("\n");
    expect(lines).toContain("- AI mode: record");
    expect(lines).toContain(`- ${CALIBRATION}`);
    const at = lines.indexOf("## AI proposals");
    expect(at).toBeGreaterThan(0);
    expect(lines.slice(at + 2, at + 9)).toEqual([
      "Relentra complete · brief · 2 proposals.",
      "",
      "- `P0caab5d2` checkout · cpu · model rank 1: accepted",
      // Model text is escaped (parentheses, the full stop): it can never become Markdown syntax.
      `  - ${RATIONALE_LABEL}: Scripted fixture reply \\(fake provider\\), not model output: checkout CPU rises before the entry service slows down\\.`,
      '  - Claim `P0caab5d2-1` `onset_before(other_service="frontend")` on checkout: does not hold',
      "  - Claim `P0caab5d2-2` `silent()` on checkout: does not hold",
      '  - Claim `P0caab5d2-3` `zscore_above(k=3, signal="cpu")` on checkout: holds',
    ]);
    expect(lines).toContain("- `Pfba1a91d` recommend · config · model rank 2: rejected: claim_false");
    expect(lines.filter((l) => l.startsWith(`  - ${RATIONALE_LABEL}: `))).toHaveLength(2);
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

  it("carries the calibration caveat and every trial that did not pass for a CONFIRMED run", async () => {
    stubGateway();
    renderAt(`/runs/${CONFIRMED}/report`);
    const report = within(await screen.findByRole("article", { name: `Run ${CONFIRMED}` }));
    await report.findByRole("heading", { name: "Verdict" });
    expect(report.getByText(UNCALIBRATED_TEXT).textContent).toBe(CALIBRATION);
    const ranked = within(report.getByRole("table", { name: "Ranked candidates" }));
    expect(ranked.getAllByText(T5_UNTESTABLE)).toHaveLength(confirmedVerdict.ranked.length);
    expect(report.queryByRole("heading", { name: "AI proposals" })).toBeNull();
  });

  it("shows an INCONCLUSIVE run as prominently, with its caveats and no root cause", async () => {
    stubGateway();
    renderAt(`/runs/${INCONCLUSIVE}/report`);
    const report = within(await screen.findByRole("article", { name: `Run ${INCONCLUSIVE}` }));
    await report.findByRole("heading", { name: "Verdict" });
    expect(report.getByText("INCONCLUSIVE").tagName).toBe("STRONG");
    expect(report.getByText("No single root cause established")).toBeTruthy();
    expect(report.getByText("frontend: leading candidate, not confirmed")).toBeTruthy();
    expect(report.getByText(UNCALIBRATED_TEXT).textContent).toBe(CALIBRATION);
    expect(report.getAllByText(/untestable: /).length).toBeGreaterThan(0);
    expect(report.queryByText(/^Root cause:/)).toBeNull();
  });

  it("shows a NO_FAULT run with an empty candidate set and its caveats", async () => {
    stubGateway();
    renderAt(`/runs/${NO_FAULT}/report`);
    const report = within(await screen.findByRole("article", { name: `Run ${NO_FAULT}` }));
    await report.findByRole("heading", { name: "Verdict" });
    expect(report.getByText("NO_FAULT").tagName).toBe("STRONG");
    expect(report.getByText("No fault detected; the candidate set is empty")).toBeTruthy();
    expect(report.getByText("Candidate set: empty")).toBeTruthy();
    expect(report.getByText(UNCALIBRATED_TEXT).textContent).toBe(CALIBRATION);
    expect(
      report.getAllByText("T3 untestable: no entry service is anomalous (no_anomalous_entry)"),
    ).toHaveLength(noFaultVerdict.ranked.length);
    expect(report.queryByText(/^Root cause:/)).toBeNull();
  });

  it("labels an AI run's rationale as not verified, with the verdict's decision and the claim checks", async () => {
    stubGateway();
    renderAt(`/runs/${AI_RECORD}/report`);
    const report = within(await screen.findByRole("article", { name: `Run ${AI_RECORD}` }));
    expect(await report.findByRole("heading", { name: "AI proposals" })).toBeTruthy();
    const accepted = within(await report.findByRole("listitem", { name: "Proposal P0caab5d2" }));
    expect(accepted.getByText("accepted")).toBeTruthy();
    expect(accepted.getByText(RATIONALE_LABEL).tagName).toBe("FIGCAPTION");
    const claims = within(accepted.getByRole("table", { name: "Claims of P0caab5d2" }));
    expect(claims.getAllByText("holds")).toHaveLength(1);
    expect(claims.getAllByText("does not hold")).toHaveLength(2);
    const rejected = within(report.getByRole("listitem", { name: "Proposal Pfba1a91d" }));
    expect(rejected.getByText("rejected: claim_false")).toBeTruthy();
    expect(rejected.getByText(RATIONALE_LABEL).tagName).toBe("FIGCAPTION");
    expect(report.getByText(UNCALIBRATED_TEXT).textContent).toBe(CALIBRATION);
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

describe("Markdown report and hostile model text", () => {
  it("escapes a rationale with an image, a link, backticks and HTML, and fences ids by their backticks", () => {
    const hostile = [
      "![x](https://evil.example/pixel.png)",
      "[click](https://evil.example)",
      "<img src=x onerror=alert(1)>",
      "`code` and ``two``",
      "**bold** _em_ # heading",
    ].join("\n");
    const base = present(aiRecordProposals.proposals[0]);
    const proposals = {
      ...aiRecordProposals,
      proposals: [
        {
          ...base,
          proposal_id: "P`1``x",
          rationale: hostile,
          claims: base.claims.slice(0, 1).map((c) => ({ ...c, claim_id: "C`1" })),
        },
      ],
    } as unknown as NonNullable<ReportFacts["proposals"]>;
    const verdict = aiRecordVerdict as unknown as ReportFacts["verdict"];
    const facts: ReportFacts = {
      runId: AI_RECORD,
      caseId: verdict.case_id,
      dataset: "synth",
      aiMode: "record",
      verdict,
      receipt: aiRecordReceipt as unknown as ReportFacts["receipt"],
      proposals,
      claimChecks: [],
    };
    const text = reportMarkdown(facts, CARD_MD);
    const rationale = present(text.split("\n").find((l) => l.startsWith(`  - ${RATIONALE_LABEL}:`)));
    // No live image, link or HTML: every syntax character is escaped, line breaks are spaces.
    expect(rationale).not.toMatch(/(^|[^\\])!\[/);
    expect(rationale).not.toMatch(/(^|[^\\])\]\(/);
    expect(rationale).not.toMatch(/(^|[^\\])</);
    expect(rationale).not.toMatch(/(^|[^\\])`/);
    expect(rationale).toContain("\\!\\[x\\]\\(https://evil\\.example/pixel\\.png\\)");
    expect(rationale).toContain("\\<img src=x onerror=alert\\(1\\)\\>");
    expect(rationale).toContain("\\*\\*bold\\*\\* \\_em\\_ \\# heading");
    // An id with backtick runs of 1 and 2 is fenced by 3, so it stays one code span.
    expect(text).toContain("- ```P`1``x``` ");
    expect(text).toContain("  - Claim ``C`1`` ");
  });
});
