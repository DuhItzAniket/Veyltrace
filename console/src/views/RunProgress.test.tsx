// Run progress (docs/06 §5.1, §3.2 events): the event stream drives the step indicator, `done`
// loads the verdict, and polling takes over when the stream is refused.
import { cleanup, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { parseSse } from "../api";
import { CONFIRMED, Raw, confirmedStatus, renderAt, sse, stubGateway } from "../test/gateway";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const running = (step: number, stepName: string) => ({
  ...confirmedStatus,
  state: "running",
  step,
  step_name: stepName,
});

describe("event stream parsing", () => {
  it("splits complete messages from the unfinished rest", () => {
    const { messages, rest } = parseSse(
      'event: started\ndata: {"step":1}\n\n: comment\nevent: finished\r\ndata: {"step":1}\r\n\r\nevent: done\nda',
    );
    expect(messages).toEqual([
      { event: "started", data: '{"step":1}' },
      { event: "finished", data: '{"step":1}' },
    ]);
    expect(rest).toBe("event: done\nda");
  });

  it("joins multi-line data and names a message without an event field 'message'", () => {
    expect(parseSse("data: a\ndata: b\n\n").messages).toEqual([{ event: "message", data: "a\nb" }]);
    expect(parseSse("event: done\ndata: {}\n\n").messages).toEqual([{ event: "done", data: "{}" }]);
  });
});

describe("run progress from the event stream", () => {
  it("moves the step indicator on each step event while the stream is open", async () => {
    const encoder = new TextEncoder();
    const event = 'event: started\ndata: {"step": 6, "step_name": "faultloom", "event": "started"}\n\n';
    const calls = stubGateway({
      [`/runs/${CONFIRMED}`]: running(4, "causync"),
      // One step event, then the stream stays open (the run is still going).
      [`/runs/${CONFIRMED}/events`]: new Raw(
        () =>
          new Response(
            new ReadableStream<Uint8Array>({
              start(controller) {
                controller.enqueue(encoder.encode(event));
              },
            }),
            { headers: { "content-type": "text/event-stream" } },
          ),
      ),
    });
    renderAt(`/runs/${CONFIRMED}`);
    expect(await screen.findByText("Running step 7 of 14 (faultloom)")).toBeTruthy();
    const stream = calls.find((c) => c.url.pathname.endsWith("/events"));
    expect(stream?.headers.get("accept")).toBe("text/event-stream");
  });

  it("loads the verdict when the stream says done", async () => {
    let finished = false;
    stubGateway({
      [`/runs/${CONFIRMED}`]: () => (finished ? confirmedStatus : running(11, "causivra.card")),
      [`/runs/${CONFIRMED}/events`]: () => {
        finished = true; // the run ends while its stream is being read
        return sse(
          { event: "started", data: { step: 12, step_name: "manifest", event: "started" } },
          { event: "done", data: { step: 13, step_name: "causivra.receipt", event: "done" } },
        );
      },
    });
    renderAt(`/runs/${CONFIRMED}`);
    expect(await screen.findByRole("region", { name: "Verdict" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Progress" })).toBeNull();
  });

  it("shows a failed run at its step with the error", async () => {
    stubGateway({
      [`/runs/${CONFIRMED}`]: { ...running(8, "relentra"), state: "failed", error: "model unreachable" },
    });
    renderAt(`/runs/${CONFIRMED}`);
    const status = await screen.findByRole("status");
    expect(status.textContent).toBe("Failed at step 9 of 14 (relentra): model unreachable");
    const steps = screen.getByRole("list", { name: "Pipeline steps" }).querySelectorAll("li");
    expect([...steps].map((li) => li.className).slice(7, 10)).toEqual(["done", "failed", "pending"]);
    expect(steps[8]?.textContent).toContain("relentra");
  });

  it("falls back to polling when the stream is refused", async () => {
    let polls = 0;
    stubGateway({
      [`/runs/${CONFIRMED}`]: () => (++polls > 2 ? confirmedStatus : running(2, "signalyth")),
      [`/runs/${CONFIRMED}/events`]: new Raw(() => new Response("", { status: 503 })),
    });
    renderAt(`/runs/${CONFIRMED}`);
    expect(await screen.findByRole("region", { name: "Verdict" }, { timeout: 6000 })).toBeTruthy();
    expect(polls).toBeGreaterThan(2);
  }, 10_000);
});
