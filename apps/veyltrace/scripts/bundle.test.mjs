// node --test (pnpm test): `pnpm bundle` merges the updater overlay exactly when the signing key is
// set, and the overlay carries the release endpoint and a public key only.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

import { BUNDLE_CONFIG, UPDATER_CONFIG, UPDATER_FLAG_ENV, bundleArgs, childEnv, signing } from "./bundle.mjs";

const APP = resolve(dirname(fileURLToPath(import.meta.url)), "..");

test("without the key: the bundle overlay only, extra options passed through", () => {
  assert.deepEqual(bundleArgs([], {}), ["build", "--config", BUNDLE_CONFIG]);
  assert.deepEqual(bundleArgs(["--bundles", "deb,appimage"], { TAURI_SIGNING_PRIVATE_KEY: "" }), [
    "build",
    "--config",
    BUNDLE_CONFIG,
    "--bundles",
    "deb,appimage",
  ]);
  assert.equal(signing({ TAURI_SIGNING_PRIVATE_KEY_PASSWORD: "x" }), false);
});

test("with the key: the updater overlay is merged after the bundle overlay", () => {
  const env = { TAURI_SIGNING_PRIVATE_KEY: "not-a-real-key" };
  assert.equal(signing(env), true);
  assert.deepEqual(bundleArgs(["--target", "aarch64-apple-darwin"], env), [
    "build",
    "--config",
    BUNDLE_CONFIG,
    "--config",
    UPDATER_CONFIG,
    "--target",
    "aarch64-apple-darwin",
  ]);
});

test("the updater overlay: signed artifacts, the release endpoint, a minisign public key", () => {
  const overlay = JSON.parse(readFileSync(join(APP, UPDATER_CONFIG), "utf8"));
  assert.equal(overlay.bundle.createUpdaterArtifacts, true);
  const updater = overlay.plugins.updater;
  assert.deepEqual(updater.endpoints, [
    "https://github.com/DuhItzAniket/Veyltrace/releases/latest/download/latest.json",
  ]);
  const key = Buffer.from(updater.pubkey, "base64").toString("utf8");
  assert.match(key, /^untrusted comment: minisign public key: [0-9A-F]{16}\n[A-Za-z0-9+/=]{56}\n$/);
  assert.doesNotMatch(key, /secret|private/i);
  assert.equal(updater.requireSignedVersion, true);
  assert.ok(Object.keys(updater).every((k) => !k.startsWith("dangerous")));
  // The plain config never turns signing on by itself.
  const base = JSON.parse(readFileSync(join(APP, "src-tauri", "tauri.conf.json"), "utf8"));
  assert.equal(base.bundle.createUpdaterArtifacts, undefined);
});

test("the app's update switch follows the key, and the build script never names the key", () => {
  const key = "not-a-real-key";
  assert.equal(childEnv({ TAURI_SIGNING_PRIVATE_KEY: key })[UPDATER_FLAG_ENV], "1");
  assert.equal(childEnv({})[UPDATER_FLAG_ENV], undefined);
  // A leftover switch from the shell never turns updates on in a build without the key.
  assert.equal(childEnv({ [UPDATER_FLAG_ENV]: "1" })[UPDATER_FLAG_ENV], undefined);
  // Cargo stores the value of every rerun-if-env-changed variable under target/ (#685 review).
  const build = readFileSync(join(APP, "src-tauri", "build.rs"), "utf8");
  const code = build.split("\n").filter((line) => !line.trim().startsWith("//"));
  assert.ok(!code.some((line) => line.includes("TAURI_SIGNING")), "build.rs code must not name the signing key");
  assert.ok(code.some((line) => line.includes("UPDATER_FLAG_ENV")));
});
