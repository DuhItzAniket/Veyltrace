// node --test (pnpm test): THIRD_PARTY_RUST.txt was written for the Cargo.lock in this checkout.
// The same check as `rust_notices.py --check`, without Python or cargo; when it fails, run
//   uv run --no-project python apps/veyltrace/scripts/rust_notices.py
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const APP = resolve(dirname(fileURLToPath(import.meta.url)), "..");

test("THIRD_PARTY_RUST.txt names the current Cargo.lock", () => {
  const lock = readFileSync(join(APP, "src-tauri", "Cargo.lock"));
  // As rust_notices.py: CRLF read as LF, so a Windows checkout hashes like Linux, and the app's own
  // version left out, so a release's version bump keeps the notices valid (#685 review).
  const text = lock
    .toString("latin1")
    .replaceAll("\r\n", "\n")
    .replace(/(\[\[package\]\]\nname = "veyltrace-app"\nversion = )"[^"\n]*"/, '$1"*"');
  const digest = createHash("sha256").update(Buffer.from(text, "latin1")).digest("hex");
  const notices = readFileSync(join(APP, "THIRD_PARTY_RUST.txt"), "utf8");
  const line = notices.split(/\r?\n/, 20).find((l) => l.startsWith("Cargo.lock sha256: "));
  assert.ok(line, "no Cargo.lock line in THIRD_PARTY_RUST.txt");
  assert.equal(line.slice("Cargo.lock sha256: ".length).trim(), digest, "Cargo.lock changed: regenerate the notices");
  // Every section is there, and the crates the shell names directly are listed.
  for (const heading of ["1. Crates", "2. Crates without a licence file", "3. Compile-time only", "4. Licence texts"]) {
    assert.ok(notices.includes(`\n${heading}`), heading);
  }
  for (const crate of ["tauri ", "tauri-plugin-updater ", "rustls ", "ring ", "hyper "]) {
    assert.ok(notices.includes(`\n${crate}`), crate);
  }
});
