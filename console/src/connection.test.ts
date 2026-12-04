// The saved connection and the pairing payloads (ADR 20261204-ak-connections-and-security): v1 QR
// codes carry a token, v2 a one-time code and the certificate's fingerprint; plain HTTP is loopback only.
import { afterEach, describe, expect, it } from "vitest";

import { formatFingerprint, isPlainRemote, loadConnection, parsePairing, saveConnection } from "./connection";

const FP = "ab12cd34ef560718293a4b5c6d7e8f90ab12cd34ef560718293a4b5c6d7e8f90";

afterEach(() => {
  window.localStorage.clear();
});

describe("parsePairing", () => {
  it("reads a v1 payload (gateways before v1.1) as an origin and a token", () => {
    expect(parsePairing('{"token":"t0k","url":"http://192.168.1.5:8107/","veyltrace_pair":1}')).toEqual({
      version: 1,
      origin: "http://192.168.1.5:8107",
      token: "t0k",
    });
  });

  it("reads a v2 payload as an origin, a one-time code and a pin", () => {
    const text = JSON.stringify({
      code: "ABCDE-FGHJK",
      fp: FP.toUpperCase(),
      url: "https://192.168.1.4:8443",
      veyltrace_pair: 2,
    });
    expect(parsePairing(text)).toEqual({
      version: 2,
      origin: "https://192.168.1.4:8443",
      code: "ABCDE-FGHJK",
      pin: FP,
    });
    // No fp: a public certificate (or loopback HTTP), nothing to pin.
    expect(
      parsePairing('{"code":"ABCDE-FGHJK","url":"https://box.example.ts.net","veyltrace_pair":2}'),
    ).toEqual({
      version: 2,
      origin: "https://box.example.ts.net",
      code: "ABCDE-FGHJK",
      pin: "",
    });
  });

  it("accepts plain HTTP in a v2 payload only for loopback", () => {
    for (const host of ["127.0.0.1:8000", "localhost:8000", "[::1]:8000"])
      expect(parsePairing(`{"code":"C","url":"http://${host}","veyltrace_pair":2}`)?.origin).toBe(
        `http://${host}`,
      );
    expect(parsePairing('{"code":"C","url":"http://192.168.1.4:8000","veyltrace_pair":2}')).toBeNull();
    expect(isPlainRemote("http://192.168.1.4:8000")).toBe(true);
    expect(isPlainRemote("https://192.168.1.4:8443")).toBe(false);
  });

  it("refuses unknown versions, malformed fingerprints and anything that is not a payload", () => {
    expect(parsePairing('{"code":"C","url":"https://x","veyltrace_pair":3}')).toBeNull();
    expect(parsePairing('{"code":"C","url":"https://x"}')).toBeNull();
    expect(parsePairing('{"code":"C","url":"https://x","fp":"abc","veyltrace_pair":2}')).toBeNull();
    expect(parsePairing(`{"code":"C","url":"https://x","fp":"${FP}0","veyltrace_pair":2}`)).toBeNull();
    expect(parsePairing('{"code":"","url":"https://x","veyltrace_pair":2}')).toBeNull();
    expect(parsePairing('{"code":"C","url":"ftp://x","veyltrace_pair":2}')).toBeNull();
    expect(parsePairing("[1]")).toBeNull();
    expect(parsePairing("not json")).toBeNull();
  });
});

describe("formatFingerprint", () => {
  it("shows a SHA-256 as 16 upper-case groups of four", () => {
    const shown = formatFingerprint(FP);
    expect(shown.split(" ")).toHaveLength(16);
    expect(shown.startsWith("AB12 CD34 EF56 0718 ")).toBe(true);
  });
});

describe("saved connection", () => {
  it("loads a connection saved before v1.1 with no pin, and keeps a saved pin", () => {
    window.localStorage.setItem("veyltrace.connection", '{"origin":"http://192.0.2.1:8000","token":"t"}');
    expect(loadConnection()).toEqual({ origin: "http://192.0.2.1:8000", token: "t", pin: "" });
    saveConnection({ origin: "https://192.0.2.1:8443", token: "t", pin: FP });
    expect(loadConnection().pin).toBe(FP);
  });
});
