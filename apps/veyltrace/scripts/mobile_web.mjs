// Assemble the web content the phone apps bundle (apps/veyltrace/README.md, #679).
//
//   node scripts/mobile_web.mjs [--console <dist>] [--out <dir>]   (or VEYLTRACE_MOBILE_CONSOLE=<dist>)
//
// The phone app has no engine: it shows the console, which connects to a paired gateway through its
// Connection screen. A console build that has that screen (it stores the `veyltrace.connection` key,
// console/src/connection.ts) is copied as is. An older build without it would be useless on a phone,
// so the stand-in Connection screen in shell/mobile/ is bundled instead: it checks the engine, saves
// the same key and opens the console the gateway serves. Output: apps/veyltrace/.mobile-web/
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

/** Write the bundle to `out` and return which source it used: "console" or "fallback". */
export function assemble(consoleDist, out) {
  rmSync(out, { recursive: true, force: true });
  mkdirSync(out, { recursive: true });
  let source;
  if (hasConnectionScreen(consoleDist)) {
    cpSync(consoleDist, out, { recursive: true });
    source = "console";
  } else {
    cpSync(join(SHELL, "mobile"), out, { recursive: true });
    for (const name of FALLBACK_SHARED) cpSync(join(SHELL, name), join(out, name));
    source = "fallback";
  }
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
  const source = assemble(consoleDist, out);
  const why =
    source === "console"
      ? "the console build has its Connection screen"
      : existsSync(join(consoleDist, "index.html"))
        ? "the console build has no Connection screen yet, so the stand-in screen is bundled"
        : `no console build at ${consoleDist}, so the stand-in screen is bundled`;
  console.log(`mobile web: ${source} (${why}) -> ${out}`);
}

if (process.argv[1] !== undefined && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main(process.argv.slice(2));
}
