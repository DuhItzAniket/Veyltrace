import { describe, expect, it } from "vitest";

import { pageHasNoGateway } from "./api";

describe("gateway origin", () => {
  it("treats the phone app's webview origin as 'no gateway set', and any other page as one", () => {
    // Final review of #679: the phone app said "Same origin as this page" for a page that holds
    // only the bundled console.
    expect(pageHasNoGateway({ protocol: "tauri:", hostname: "localhost" })).toBe(true);
    expect(pageHasNoGateway({ protocol: "http:", hostname: "tauri.localhost" })).toBe(true);
    expect(pageHasNoGateway({ protocol: "https:", hostname: "tauri.localhost" })).toBe(true);
    expect(pageHasNoGateway({ protocol: "http:", hostname: "127.0.0.1" })).toBe(false);
  });
});
