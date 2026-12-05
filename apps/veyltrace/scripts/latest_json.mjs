// Write the `latest.json` a GitHub Release carries for the desktop updater (README, "Signing"; #685).
//
//   node scripts/latest_json.mjs --version 1.1.0 --tag v1.1.0 [--notes-file notes.md] [--date <RFC 3339>]
//       --asset windows-x86_64-nsis=<Veyltrace_1.1.0_x64-setup.exe>
//       --asset linux-x86_64-appimage=<Veyltrace_1.1.0_amd64.AppImage>
//       --asset darwin-aarch64-app=<Veyltrace.app.tar.gz> ...   [--out latest.json]
//
// Each asset is an updater artifact of a signed build (`pnpm bundle` with the key, see
// scripts/bundle.mjs) with its `.sig` beside it; the signature text goes into the manifest and the
// asset's download URL is the release's (github.com/<repo>/releases/download/<tag>/<file name>).
// Upload the assets, their .sig files and latest.json to the release: the app asks for
// releases/latest/download/latest.json, so only the release GitHub marks Latest is offered.
//
// Platform keys are the updater's `{os}-{arch}-{bundle type}` (it tries that first, then
// `{os}-{arch}`); each asset is also written under its `{os}-{arch}` key unless another asset
// already claims it, the first one given winning.

import { readFileSync, writeFileSync } from "node:fs";
import { basename } from "node:path";
import { fileURLToPath } from "node:url";
import { resolve } from "node:path";

export const REPOSITORY = "DuhItzAniket/Veyltrace";
/** `{os}-{arch}-{bundle type}` keys the shell's targets produce. */
export const PLATFORMS = [
  "windows-x86_64-nsis",
  "linux-x86_64-appimage",
  "linux-x86_64-deb",
  "darwin-aarch64-app",
  "darwin-x86_64-app",
];

/** The `{os}-{arch}` fallback key of a platform key. */
export function baseKey(platform) {
  return platform.split("-").slice(0, 2).join("-");
}

export function parseArgs(argv) {
  const opts = { assets: [] };
  for (let i = 0; i < argv.length; i += 1) {
    const flag = argv[i];
    const value = argv[i + 1];
    if (value === undefined) throw new Error(`${flag} needs a value`);
    i += 1;
    if (flag === "--asset") {
      const at = value.indexOf("=");
      if (at <= 0) throw new Error(`--asset wants <platform>=<file>, got ${value}`);
      const platform = value.slice(0, at);
      if (!PLATFORMS.includes(platform)) throw new Error(`unknown platform ${platform}; use ${PLATFORMS.join(", ")}`);
      opts.assets.push({ platform, file: value.slice(at + 1) });
    } else if (["--version", "--tag", "--notes-file", "--date", "--out"].includes(flag)) {
      opts[flag.slice(2).replace("-file", "File")] = value;
    } else {
      throw new Error(`unknown option ${flag}`);
    }
  }
  if (!opts.version) throw new Error("--version is required");
  if (!/^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$/.test(opts.version)) throw new Error(`not a semver version: ${opts.version}`);
  if (opts.assets.length === 0) throw new Error("at least one --asset is required");
  opts.tag ??= `v${opts.version}`;
  return opts;
}

/**
 * The version a `.sig` text was signed for: the `version:` field of its minisign trusted comment
 * (tab-separated fields), as tauri-plugin-updater's `signed_version` reads it; null when it has none.
 */
export function signedVersion(signature) {
  let text;
  try {
    text = Buffer.from(signature, "base64").toString("utf8");
  } catch {
    return null;
  }
  const line = text.split(/\r?\n/).find((l) => l.startsWith("trusted comment: "));
  if (line === undefined) return null;
  const field = line.slice("trusted comment: ".length).split("\t").find((f) => f.startsWith("version:"));
  return field === undefined ? null : field.slice("version:".length);
}

/**
 * The manifest: version, notes, pub_date and one entry per platform. `readSig(file)` returns the
 * text of `<file>.sig`.
 */
export function manifest({ version, tag, notes, date, assets }, readSig) {
  const platforms = {};
  for (const { platform, file } of assets) {
    const name = basename(file);
    const signature = readSig(file).trim();
    if (signature === "") throw new Error(`${file}.sig is empty`);
    // The app requires the signed version to match (requireSignedVersion): a mismatch would make
    // every install fail on users' machines, so it is refused here (#685 Phase 3 review).
    const signed = signedVersion(signature);
    if (signed === null) throw new Error(`${file}.sig names no version; sign it with Tauri CLI 2.12.6 or newer`);
    if (signed.replace(/^v/, "") !== version.replace(/^v/, ""))
      throw new Error(`${file}.sig was signed for ${signed}, not ${version}`);
    const entry = {
      signature,
      url: `https://github.com/${REPOSITORY}/releases/download/${encodeURIComponent(tag)}/${encodeURIComponent(name)}`,
    };
    platforms[platform] = entry;
    platforms[baseKey(platform)] ??= entry;
  }
  const out = { version, notes: notes ?? "", platforms };
  if (date) out.pub_date = date;
  return out;
}

function main(argv) {
  const opts = parseArgs(argv);
  const notes = opts.notesFile ? readFileSync(opts.notesFile, "utf8").trim() : "";
  const date = opts.date ?? new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
  const json = manifest({ ...opts, notes, date }, (file) => readFileSync(`${file}.sig`, "utf8"));
  const text = JSON.stringify(json, null, 2) + "\n";
  if (opts.out) writeFileSync(opts.out, text);
  else process.stdout.write(text);
}

if (process.argv[1] !== undefined && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    main(process.argv.slice(2));
  } catch (err) {
    console.error(`latest.json: ${err instanceof Error ? err.message : String(err)}`);
    process.exit(1);
  }
}
