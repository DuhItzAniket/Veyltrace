// Assemble the web content the phone apps bundle (apps/veyltrace/README.md, #679).
//
//   node scripts/mobile_web.mjs [--console <dist>] [--out <dir>] [--allow-fallback]
//   (or VEYLTRACE_MOBILE_CONSOLE=<dist>, VEYLTRACE_MOBILE_ALLOW_FALLBACK=1)
//
// The phone app has no engine: it shows the console, which connects to a paired gateway through its
// Connection screen. A console build that has that screen (it stores the `veyltrace.connection` key,
// console/src/connection.ts) is copied as is. An older build without it would be useless on a phone,
// and so is the stand-in Connection screen in shell/mobile/: it checks the engine and saves the same
// key, but cannot show runs (the console the gateway serves never sees the saved token). The script
// therefore refuses (exit 1) to build a phone bundle without the Connection screen, unless the
// stand-in is asked for explicitly, for a test build. Output: apps/veyltrace/.mobile-web/
// (gitignored), the `frontendDist` of tauri.android.conf.json and tauri.ios.conf.json.

import { cpSync, existsSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const APP = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const SHELL = join(APP, "shell");
/** The marker of a console build with its own Connection screen. */
export const CONNECTION_MARKER = "veyltrace.connection";
/** Files of the stand-in screen: its own folder plus the shared palette and mark. */
const FALLBACK_SHARED = ["shell.css", "mark.svg"];
/** Inter for shell.css's @font-face, when scripts/shell_fonts.mjs has put it there (gitignored). */
const FALLBACK_FONTS = "fonts";
/**
 * The licence notices of the Rust crates compiled into the app (scripts/rust_notices.py, #685).
 * The phone apps carry them in their web content, beside the console (`/THIRD_PARTY_RUST.txt`).
 */
export const RUST_NOTICES = "THIRD_PARTY_RUST.txt";

/** Every file under `dir`, sorted, as paths relative to it. */
function walk(dir, prefix = "") {
  return readdirSync(dir)
    .sort()
    .flatMap((name) => {
      const rel = prefix === "" ? name : `${prefix}/${name}`;
      return statSync(join(dir, name)).isDirectory() ? walk(join(dir, name), rel) : [rel];
    });
}

/** True when `dist` is a console build whose scripts carry the connection key. */
export function hasConnectionScreen(dist) {
  if (!existsSync(join(dist, "index.html"))) return false;
  return walk(dist)
    .filter((rel) => rel.endsWith(".js"))
    .some((rel) => readFileSync(join(dist, rel), "utf8").includes(CONNECTION_MARKER));
}

/** True when the stand-in screen was asked for, by flag or environment. */
export function fallbackAllowed(argv, env) {
  return argv.includes("--allow-fallback") || env.VEYLTRACE_MOBILE_ALLOW_FALLBACK === "1";
}

/**
 * Write the bundle to `out` and return which source it used: "console" or "fallback". `notices` is
 * the Rust crates' licence file, copied in when it exists.
 */
export function assemble(consoleDist, out, notices = join(APP, RUST_NOTICES)) {
  rmSync(out, { recursive: true, force: true });
  mkdirSync(out, { recursive: true });
  let source;
  if (hasConnectionScreen(consoleDist)) {
    cpSync(consoleDist, out, { recursive: true });
    source = "console";
  } else {
    cpSync(join(SHELL, "mobile"), out, { recursive: true });
    for (const name of FALLBACK_SHARED) cpSync(join(SHELL, name), join(out, name));
    if (existsSync(join(SHELL, FALLBACK_FONTS))) {
      cpSync(join(SHELL, FALLBACK_FONTS), join(out, FALLBACK_FONTS), { recursive: true });
    }
    source = "fallback";
  }
  if (existsSync(notices)) cpSync(notices, join(out, RUST_NOTICES));
  writeFileSync(join(out, "MOBILE_WEB.json"), JSON.stringify({ source, files: walk(out) }, null, 2) + "\n");
  return source;
}

function main(argv) {
  const arg = (flag, fallback) => {
    const at = argv.indexOf(flag);
    return at >= 0 && at + 1 < argv.length ? resolve(argv[at + 1]) : fallback;
  };
  // VEYLTRACE_MOBILE_CONSOLE lets `tauri android build` (whose beforeBuildCommand runs this script
  // with no arguments) bundle another console build, for example one from a branch.
  const envDist = process.env.VEYLTRACE_MOBILE_CONSOLE;
  const consoleDist = arg(
    "--console",
    envDist !== undefined && envDist !== "" ? resolve(envDist) : resolve(APP, "../../console/dist"),
  );
  const out = arg("--out", join(APP, ".mobile-web"));
  if (!hasConnectionScreen(consoleDist)) {
    const missing = existsSync(join(consoleDist, "index.html"))
      ? `the console build at ${consoleDist} has no Connection screen`
      : `there is no console build at ${consoleDist}`;
    if (!fallbackAllowed(argv, process.env)) {
      console.error(
        `mobile web: ${missing}. A phone app without it cannot show runs. Build the console with its ` +
          "Connection screen, or pass --allow-fallback (VEYLTRACE_MOBILE_ALLOW_FALLBACK=1) for a test " +
          "build with the stand-in screen.",
      );
      process.exit(1);
    }
    console.error(
      `mobile web: WARNING: ${missing}. Bundling the stand-in screen as asked: it checks a connection ` +
        "but cannot show runs. Do not ship this build.",
    );
  }
  const source = assemble(consoleDist, out);
  console.log(`mobile web: ${source} -> ${out}`);
}

if (process.argv[1] !== undefined && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main(process.argv.slice(2));
}
