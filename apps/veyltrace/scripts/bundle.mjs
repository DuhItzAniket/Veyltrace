// Build the desktop installer (apps/veyltrace/README.md, "Building" and "Signing", #679, #685).
//
//   node scripts/bundle.mjs [tauri build options]   (pnpm bundle)
//
// `tauri build --config src-tauri/tauri.bundle.json`, the overlay scripts/build_runtime.py writes
// (the runtime, the console, the Rust notices). With TAURI_SIGNING_PRIVATE_KEY in the environment
// it also merges src-tauri/tauri.updater.conf.json: the updater's public key and endpoint, and
// `bundle.createUpdaterArtifacts`, so the CLI signs the update artifacts (.sig files) with that key.
// The same variable turns updates on in the app itself (src-tauri/build.rs), so a build is either
// signed and able to update, or neither. Without the key the build is exactly as before.
//
// The key's value is never printed or passed on the command line: the CLI reads it, and its
// password (TAURI_SIGNING_PRIVATE_KEY_PASSWORD), from the environment.

import { spawn } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const APP = resolve(dirname(fileURLToPath(import.meta.url)), "..");
export const BUNDLE_CONFIG = "src-tauri/tauri.bundle.json";
export const UPDATER_CONFIG = "src-tauri/tauri.updater.conf.json";
export const SIGNING_KEY_ENV = "TAURI_SIGNING_PRIVATE_KEY";

/** True when the environment carries an updater signing key (its value is not looked at). */
export function signing(env) {
  const key = env[SIGNING_KEY_ENV];
  return typeof key === "string" && key.length > 0;
}

/** The Tauri CLI arguments: the bundle overlay, the updater overlay when signing, then `argv`. */
export function bundleArgs(argv, env) {
  const args = ["build", "--config", BUNDLE_CONFIG];
  if (signing(env)) args.push("--config", UPDATER_CONFIG);
  return [...args, ...argv];
}

function main(argv) {
  const args = bundleArgs(argv, process.env);
  console.log(
    signing(process.env)
      ? `bundle: signed updater artifacts on (${SIGNING_KEY_ENV} is set; ${UPDATER_CONFIG} merged)`
      : `bundle: updates off in this build (${SIGNING_KEY_ENV} is not set)`,
  );
  const child = spawn("tauri", args, { cwd: APP, stdio: "inherit", shell: process.platform === "win32" });
  child.on("close", (code) => process.exit(code ?? 1));
}

if (process.argv[1] !== undefined && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main(process.argv.slice(2));
}
