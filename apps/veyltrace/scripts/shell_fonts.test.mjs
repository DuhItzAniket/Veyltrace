// node --test (pnpm test): the shell pages get the console's Inter face and its licence, and
// shell.css names that same file.
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { test } from "node:test";

import { FACE, copyFonts } from "./shell_fonts.mjs";

const APP = resolve(dirname(fileURLToPath(import.meta.url)), "..");

test("fonts: the face and the OFL licence are copied, stale files removed", () => {
  const root = mkdtempSync(join(tmpdir(), "vt-fonts-"));
  try {
    const pkg = join(root, "console", "node_modules", "@fontsource-variable", "inter");
    mkdirSync(join(pkg, "files"), { recursive: true });
    writeFileSync(join(pkg, "files", FACE), "woff2");
    writeFileSync(join(pkg, "LICENSE"), "SIL Open Font License");
    const out = join(root, "fonts");
    mkdirSync(out);
    writeFileSync(join(out, "old.woff2"), "x");
    assert.deepEqual(copyFonts(join(root, "console"), out), [FACE, "LICENSE-Inter.txt"]);
    assert.deepEqual(readdirSync(out).sort(), ["LICENSE-Inter.txt", FACE].sort());
    assert.equal(readFileSync(join(out, FACE), "utf8"), "woff2");
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("fonts: a console without node_modules is an error, not a silent fallback", () => {
  const root = mkdtempSync(join(tmpdir(), "vt-fonts-"));
  try {
    assert.throws(() => copyFonts(root, join(root, "fonts")), /pnpm -C console install/);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("shell.css: Inter first, and the @font-face points at the copied face", () => {
  const css = readFileSync(join(APP, "shell", "shell.css"), "utf8");
  assert.ok(css.includes(`url("fonts/${FACE}")`));
  assert.match(css, /--font: "Inter Variable", "Inter", system-ui/);
});

/** The custom properties declared in the first block of `css` that starts at `selector`. */
function tokens(css, selector) {
  const start = css.indexOf(selector);
  assert.ok(start >= 0, `${selector} not found`);
  const body = css.slice(css.indexOf("{", start) + 1, css.indexOf("}", start));
  return Object.fromEntries([...body.matchAll(/(--[a-z0-9-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
}

test("shell.css: every token has the console's value, in light and dark", () => {
  const shell = readFileSync(join(APP, "shell", "shell.css"), "utf8");
  const consoleCss = readFileSync(join(APP, "..", "..", "console", "src", "styles.css"), "utf8");
  const pairs = [
    [tokens(shell, ":root {"), tokens(consoleCss, ":root {")],
    [tokens(shell, "@media (prefers-color-scheme: dark)"), tokens(consoleCss, ':root:not([data-theme="light"])')],
  ];
  for (const [mine, theirs] of pairs) {
    assert.ok(Object.keys(mine).length >= 15);
    for (const [name, value] of Object.entries(mine)) assert.equal(value, theirs[name], name);
  }
});
