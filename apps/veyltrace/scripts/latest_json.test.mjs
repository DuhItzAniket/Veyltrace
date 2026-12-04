// node --test (pnpm test): the updater manifest names every platform the way the updater looks it
// up, with the release's download URLs and the .sig texts.
import assert from "node:assert/strict";
import { test } from "node:test";

import { baseKey, manifest, parseArgs, signedVersion } from "./latest_json.mjs";

/** A .sig text as the Tauri CLI writes it: base64 of minisign's signature file. */
function sig(name, version) {
  const fields = [`timestamp:1764900000`, `file:${name}`, ...(version === null ? [] : [`version:${version}`])];
  const text = [
    "untrusted comment: signature from tauri secret key",
    `RUQ${name}`,
    `trusted comment: ${fields.join("\t")}`,
    "Z2xvYmFs",
    "",
  ].join("\n");
  return Buffer.from(text, "utf8").toString("base64");
}

test("arguments: version, tag defaulting to v<version>, known platforms only", () => {
  const opts = parseArgs(["--version", "1.1.0", "--asset", "windows-x86_64-nsis=out/Veyltrace_1.1.0_x64-setup.exe"]);
  assert.equal(opts.tag, "v1.1.0");
  assert.deepEqual(opts.assets, [{ platform: "windows-x86_64-nsis", file: "out/Veyltrace_1.1.0_x64-setup.exe" }]);
  assert.equal(parseArgs(["--version", "1.1.0", "--notes-file", "n.md", "--asset", "darwin-aarch64-app=a"]).notesFile, "n.md");
  assert.throws(() => parseArgs(["--version", "1.1", "--asset", "darwin-aarch64-app=a"]), /semver/);
  assert.throws(() => parseArgs(["--version", "1.1.0"]), /at least one --asset/);
  assert.throws(() => parseArgs(["--version", "1.1.0", "--asset", "windows-arm64-msi=x"]), /unknown platform/);
  assert.throws(() => parseArgs(["--version", "1.1.0", "--asset", "x"]), /<platform>=<file>/);
  assert.throws(() => parseArgs(["--version"]), /needs a value/);
});

test("manifest: bundle-type keys, the os-arch fallback to the first asset, release URLs", () => {
  const sigs = { a: `${sig("a", "1.1.0")}\n`, b: sig("b", "1.1.0"), c: sig("c", "v1.1.0") };
  const json = manifest(
    {
      version: "1.1.0",
      tag: "v1.1.0",
      notes: "Fixes.",
      date: "2026-12-05T10:00:00Z",
      assets: [
        { platform: "linux-x86_64-appimage", file: "dir/a" },
        { platform: "linux-x86_64-deb", file: "b" },
        { platform: "windows-x86_64-nsis", file: "Veyltrace_1.1.0_x64-setup.exe" },
      ],
    },
    (file) => sigs[file.replace("dir/", "")] ?? sigs.c,
  );
  assert.equal(json.version, "1.1.0");
  assert.equal(json.pub_date, "2026-12-05T10:00:00Z");
  assert.deepEqual(Object.keys(json.platforms).sort(), [
    "linux-x86_64",
    "linux-x86_64-appimage",
    "linux-x86_64-deb",
    "windows-x86_64",
    "windows-x86_64-nsis",
  ]);
  assert.equal(json.platforms["linux-x86_64"].signature, sig("a", "1.1.0"));
  assert.equal(
    json.platforms["windows-x86_64"].url,
    "https://github.com/DuhItzAniket/Veyltrace/releases/download/v1.1.0/Veyltrace_1.1.0_x64-setup.exe",
  );
  assert.equal(baseKey("darwin-aarch64-app"), "darwin-aarch64");
  assert.throws(() => manifest({ version: "1", tag: "v1", assets: [{ platform: "darwin-aarch64-app", file: "x" }] }, () => " "), /empty/);
});

test("manifest: every signature must name the release's version (the app requires it)", () => {
  const one = (signature) => () =>
    manifest({ version: "1.1.0", tag: "v1.1.0", assets: [{ platform: "windows-x86_64-nsis", file: "x" }] }, () => signature);
  assert.equal(signedVersion(sig("x", "1.1.0")), "1.1.0");
  assert.equal(signedVersion(sig("x", null)), null);
  assert.throws(one(sig("x", "1.0.1")), /signed for 1\.0\.1, not 1\.1\.0/);
  assert.throws(one(sig("x", null)), /names no version/);
  assert.doesNotThrow(one(sig("x", "1.1.0")));
});
