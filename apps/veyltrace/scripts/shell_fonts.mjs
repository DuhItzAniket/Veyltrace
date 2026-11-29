// Put Inter into the desktop shell pages (splash, engine error, pairing; apps/veyltrace/README.md).
//
//   node scripts/shell_fonts.mjs [--console <dir>]
//
// The console bundles Inter from npm (@fontsource-variable/inter, no CDN). The shell pages are the
// app's own frontendDist (shell/), so they need their own copy: this script copies the latin
// variable face the console uses, with its SIL OFL licence, from the console's node_modules into
// shell/fonts/ (gitignored). `pnpm run console`, the Tauri beforeBuildCommand, runs it after the
// console build. Without it the pages fall back to system-ui.

import { copyFileSync, existsSync, mkdirSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const APP = resolve(dirname(fileURLToPath(import.meta.url)), "..");
/** The face shell.css names in its @font-face rule. */
export const FACE = "inter-latin-wght-normal.woff2";

/** Copy the face and its licence from `consoleDir`'s node_modules into `out`; returns the files. */
export function copyFonts(consoleDir, out) {
  const pkg = join(consoleDir, "node_modules", "@fontsource-variable", "inter");
  const sources = [
    [join(pkg, "files", FACE), FACE],
    [join(pkg, "LICENSE"), "LICENSE-Inter.txt"],
  ];
  for (const [src] of sources) {
    if (!existsSync(src)) throw new Error(`${src} is missing: run pnpm -C console install first`);
  }
  rmSync(out, { recursive: true, force: true });
  mkdirSync(out, { recursive: true });
  for (const [src, name] of sources) copyFileSync(src, join(out, name));
  return sources.map(([, name]) => name);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const at = process.argv.indexOf("--console");
  const consoleDir = at > 0 ? resolve(process.argv[at + 1]) : resolve(APP, "..", "..", "console");
  try {
    const files = copyFonts(consoleDir, join(APP, "shell", "fonts"));
    console.log(`shell fonts: ${files.join(", ")}`);
  } catch (err) {
    console.error(`shell fonts: ${err instanceof Error ? err.message : String(err)}`);
    process.exit(1);
  }
}
