// node --test scripts/  (pnpm test): the phone bundle's source choice and the stand-in Connection
// screen's parsing, storage and error wording.
import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import {
  CONNECTION_KEY,
  authHeaders,
  explainFailure,
  normaliseOrigin,
  parsePairing,
  readConnection,
  writeConnection,
} from "../shell/mobile/connect-lib.js";
import { RUST_NOTICES, assemble, fallbackAllowed, hasConnectionScreen } from "./mobile_web.mjs";

function memoryStorage(initial = {}) {
  const data = new Map(Object.entries(initial));
  return {
    getItem: (k) => (data.has(k) ? data.get(k) : null),
    setItem: (k, v) => data.set(k, String(v)),
    removeItem: (k) => data.delete(k),
    data,
  };
}

function fakeConsole(root, script) {
  mkdirSync(join(root, "assets"), { recursive: true });
  writeFileSync(join(root, "index.html"), "<!doctype html><div id=root></div>");
  writeFileSync(join(root, "assets", "index-abc.js"), script);
  return root;
}

test("origins: scheme added for a bare host, path dropped, non-http refused", () => {
  assert.equal(normaliseOrigin(" 192.168.1.20:8765 "), "http://192.168.1.20:8765");
  assert.equal(normaliseOrigin("https://box.tail1234.ts.net/api/v1"), "https://box.tail1234.ts.net");
  assert.equal(normaliseOrigin("HTTP://Example.LAN:80/"), "http://example.lan");
  assert.equal(normaliseOrigin(""), "");
  assert.equal(normaliseOrigin("ftp://host"), null);
  assert.equal(normaliseOrigin("http://"), null);
});

test("pairing payload: the gateway's JSON fills both fields, anything else is refused", () => {
  const text = '{"token":"t0k","url":"http://192.168.1.20:8765","veyltrace_pair":1}';
  assert.deepEqual(parsePairing(text), { origin: "http://192.168.1.20:8765", token: "t0k" });
  assert.equal(parsePairing('{"token":"t","url":"http://h:1","veyltrace_pair":2}'), null);
  assert.equal(parsePairing('{"url":"http://h:1","veyltrace_pair":1}'), null);
  assert.equal(parsePairing("http://h:1"), null);
  assert.equal(parsePairing(""), null);
});

test("storage: the console's key and shape, malformed or blocked storage reads as empty", () => {
  const storage = memoryStorage();
  assert.ok(writeConnection(storage, { origin: "http://h:1", token: "t" }));
  assert.deepEqual(JSON.parse(storage.data.get(CONNECTION_KEY)), { origin: "http://h:1", token: "t" });
  assert.deepEqual(readConnection(storage), { origin: "http://h:1", token: "t" });
  writeConnection(storage, { origin: "", token: "" });
  assert.equal(storage.data.has(CONNECTION_KEY), false);
  assert.deepEqual(readConnection(memoryStorage({ [CONNECTION_KEY]: "{oops" })), { origin: "", token: "" });
  const blocked = { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("blocked"); } };
  assert.deepEqual(readConnection(blocked), { origin: "", token: "" });
  assert.equal(writeConnection(blocked, { origin: "http://h:1", token: "" }), false);
});

test("headers carry the token only when there is one", () => {
  assert.deepEqual(authHeaders(""), {});
  assert.deepEqual(authHeaders("abc"), { Authorization: "Bearer abc" });
});

test("failures are explained in words", () => {
  assert.match(explainFailure("health", 0, "http://h:1"), /No answer from http:\/\/h:1/);
  assert.match(explainFailure("health", 0, "https://h:1"), /certificate/);
  assert.match(explainFailure("auth", 401, "http://h:1"), /refused the token/);
  assert.match(explainFailure("health", 404, "http://h:1"), /not a Veyltrace engine/);
});

test("bundle: a console with its Connection screen is used, otherwise the stand-in screen", () => {
  const root = mkdtempSync(join(tmpdir(), "vt-mobile-web-"));
  try {
    const withScreen = fakeConsole(join(root, "new"), 'const KEY="veyltrace.connection";');
    const without = fakeConsole(join(root, "old"), "console.log(1);");
    assert.equal(hasConnectionScreen(withScreen), true);
    assert.equal(hasConnectionScreen(without), false);
    assert.equal(hasConnectionScreen(join(root, "missing")), false);

    const out = join(root, "out");
    const notices = join(root, RUST_NOTICES);
    writeFileSync(notices, "Rust crates: MIT OR Apache-2.0\n");
    assert.equal(assemble(withScreen, out, notices), "console");
    assert.ok(existsSync(join(out, "assets", "index-abc.js")));
    // The Rust crates' licences travel with the phone app's web content.
    assert.equal(readFileSync(join(out, RUST_NOTICES), "utf8"), "Rust crates: MIT OR Apache-2.0\n");
    assert.ok(JSON.parse(readFileSync(join(out, "MOBILE_WEB.json"), "utf8")).files.includes(RUST_NOTICES));
    // The real file, which scripts/rust_notices.py writes, is committed.
    assert.ok(existsSync(join(dirname(fileURLToPath(import.meta.url)), "..", RUST_NOTICES)));

    assert.equal(assemble(without, out, join(root, "absent.txt")), "fallback");
    assert.equal(existsSync(join(out, RUST_NOTICES)), false);
    assert.equal(existsSync(join(out, "assets")), false, "a previous bundle is cleared first");
    for (const name of ["index.html", "mobile.js", "connect-lib.js", "mobile.css", "shell.css", "mark.svg"]) {
      assert.ok(existsSync(join(out, name)), name);
    }
    // shell.css names fonts/inter-latin-wght-normal.woff2; the face is copied when shell_fonts.mjs put it there.
    const shellFace = join(dirname(fileURLToPath(import.meta.url)), "..", "shell", "fonts", "inter-latin-wght-normal.woff2");
    assert.equal(existsSync(join(out, "fonts", "inter-latin-wght-normal.woff2")), existsSync(shellFace));
    const manifest = JSON.parse(readFileSync(join(out, "MOBILE_WEB.json"), "utf8"));
    assert.equal(manifest.source, "fallback");
    assert.deepEqual(manifest.files, [...manifest.files].sort());
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("bundle: the stand-in screen only when asked for", () => {
  assert.equal(fallbackAllowed([], {}), false);
  assert.equal(fallbackAllowed(["--allow-fallback"], {}), true);
  assert.equal(fallbackAllowed([], { VEYLTRACE_MOBILE_ALLOW_FALLBACK: "1" }), true);
  assert.equal(fallbackAllowed([], { VEYLTRACE_MOBILE_ALLOW_FALLBACK: "0" }), false);
});
