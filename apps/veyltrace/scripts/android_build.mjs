// Build the Android APK (apps/veyltrace/README.md, "Android", #679).
//
//   node scripts/android_build.mjs [--release] [--target aarch64[,armv7,i686,x86_64]]   (pnpm android)
//
// This is `tauri android build --apk` plus one Windows fix. After cargo builds the Rust library,
// the Tauri CLI symlinks it into gen/android/app/src/main/jniLibs/<abi>/. Windows allows symlinks
// only in Developer Mode or with SeCreateSymbolicLinkPrivilege, so without them the build stops
// at "Creation symbolic link is not allowed". The library is already built at that point, so this
// script copies it into jniLibs and runs the same Gradle assemble task, skipping the rustBuild
// tasks (they would call the CLI and hit the same symlink). Every other host runs the plain CLI.
//
// Needs ANDROID_HOME, NDK_HOME and JAVA_HOME (JDK 17 or 21) in the environment; the README lists
// the versions used. Prints the APK paths at the end.
//
// Release signing (README, "Signing"): Gradle (gen/android/app/build.gradle.kts) reads the upload
// keystore from VEYLTRACE_ANDROID_KEYSTORE, VEYLTRACE_ANDROID_KEYSTORE_PASSWORD,
// VEYLTRACE_ANDROID_KEY_ALIAS and optional VEYLTRACE_ANDROID_KEY_PASSWORD, else from
// gen/android/keystore.properties. This script passes its environment on unchanged and says
// whether each APK is signed; it never prints a path, alias or password from either source.

import { spawn } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const APP = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const TAURI = join(APP, "src-tauri");
const ANDROID = join(TAURI, "gen", "android");
const LIB = "libveyltrace_app_lib.so";
const SYMLINK_REFUSED = "Creation symbolic link is not allowed";

/** Tauri's Android target names and what Cargo, the NDK and the Gradle flavors call each one. */
export const TARGETS = {
  aarch64: { triple: "aarch64-linux-android", abi: "arm64-v8a", arch: "arm64" },
  armv7: { triple: "armv7-linux-androideabi", abi: "armeabi-v7a", arch: "arm" },
  i686: { triple: "i686-linux-android", abi: "x86", arch: "x86" },
  x86_64: { triple: "x86_64-linux-android", abi: "x86_64", arch: "x86_64" },
};

const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);

/**
 * The Gradle command line that assembles what `tauri android build --apk` would, minus the rust
 * build tasks: one ABI flavor for one target, the universal flavor (with the CLI's ABI list
 * properties) for several.
 */
export function gradleArgs(targets, release) {
  const profile = release ? "Release" : "Debug";
  const specs = targets.map((t) => TARGETS[t]);
  const skip = specs.flatMap((s) => ["-x", `rustBuild${cap(s.arch)}${profile}`]);
  if (specs.length === 1) return [`assemble${cap(specs[0].arch)}${profile}`, ...skip];
  return [
    `assembleUniversal${profile}`,
    `-PabiList=${specs.map((s) => s.abi).join(",")}`,
    `-ParchList=${specs.map((s) => s.arch).join(",")}`,
    `-PtargetList=${targets.join(",")}`,
    ...skip,
  ];
}

/** The signing settings, each from the environment first, then from keystore.properties. */
const SIGNING = [
  { env: "VEYLTRACE_ANDROID_KEYSTORE", property: "storeFile" },
  { env: "VEYLTRACE_ANDROID_KEYSTORE_PASSWORD", property: "storePassword" },
  { env: "VEYLTRACE_ANDROID_KEY_ALIAS", property: "keyAlias" },
];

/** The keys of a Java .properties text that have a value (`key=value` or `key: value` lines). */
export function propertyKeys(text) {
  const keys = new Set();
  for (const line of text.split(/\r?\n/)) {
    const m = /^\s*([^#!\s=:][^=:\s]*)\s*[=:]\s*(\S.*)?$/.exec(line);
    if (m !== null && m[2] !== undefined) keys.add(m[1]);
  }
  return keys;
}

/**
 * Where the release build's signing comes from, as Gradle decides it: "environment",
 * "keystore.properties", "environment and keystore.properties", "partial" (Gradle stops and names
 * what is missing) or "none" (unsigned). Looks only at which settings are present, never at values.
 */
export function signingSource(env, propertiesText) {
  const fromFile = propertyKeys(propertiesText ?? "");
  const sources = SIGNING.map(({ env: name, property }) => {
    if ((env[name] ?? "") !== "") return "environment";
    return fromFile.has(property) ? "keystore.properties" : null;
  });
  const found = sources.filter((s) => s !== null);
  if (found.length === 0) return "none";
  if (found.length < SIGNING.length) return "partial";
  const distinct = [...new Set(found)].sort();
  return distinct.length === 1 ? distinct[0] : "environment and keystore.properties";
}

/** How an APK from Gradle is signed, from its name (AGP marks an unsigned release "-unsigned"). */
export function apkSigning(path) {
  const name = path.replace(/^.*[\\/]/, "");
  if (name.endsWith("-unsigned.apk")) return "unsigned: it does not install";
  // Debug builds, their instrumented-test APK included (`-debug-androidTest.apk`), use the debug key.
  if (/-debug(-androidTest)?\.apk$/.test(name)) return "signed with the debug key";
  return "signed with the release key";
}

export function parseArgs(argv) {
  const release = argv.includes("--release");
  const at = argv.indexOf("--target");
  const targets = at >= 0 && at + 1 < argv.length ? argv[at + 1].split(",") : ["aarch64"];
  for (const t of targets) {
    if (!(t in TARGETS)) throw new Error(`unknown target ${t}; use ${Object.keys(TARGETS).join(", ")}`);
  }
  return { release, targets };
}

/** Run a command, echo its output, and return its exit code and combined text. */
function run(cmd, args, cwd) {
  return new Promise((done) => {
    const child = spawn(cmd, args, { cwd, shell: process.platform === "win32", env: process.env });
    let text = "";
    const tee = (stream, sink) =>
      stream.on("data", (chunk) => {
        text += chunk.toString();
        sink.write(chunk);
      });
    tee(child.stdout, process.stdout);
    tee(child.stderr, process.stderr);
    child.on("close", (code) => done({ code: code ?? 1, text }));
  });
}

function apks(dir) {
  if (!existsSync(dir)) return [];
  return readdirSync(dir)
    .sort()
    .flatMap((name) => {
      const path = join(dir, name);
      if (statSync(path).isDirectory()) return apks(path);
      return name.endsWith(".apk") ? [path] : [];
    });
}

async function main(argv) {
  const { release, targets } = parseArgs(argv);
  for (const key of ["ANDROID_HOME", "NDK_HOME", "JAVA_HOME"]) {
    if (!process.env[key]) {
      console.error(`android build: ${key} is not set (apps/veyltrace/README.md, "Android").`);
      process.exit(2);
    }
  }
  if (release) {
    const props = join(ANDROID, "keystore.properties");
    const source = signingSource(process.env, existsSync(props) ? readFileSync(props, "utf8") : "");
    const say = {
      none: 'no upload keystore is set, so the release APK will be unsigned (README, "Signing").',
      partial: "the upload keystore is only partly set; Gradle will stop and name what is missing.",
    };
    console.log(`android build: ${say[source] ?? `signing the release APK with the upload keystore from ${source}.`}`);
  }
  const cli = ["tauri", "android", "build", "--apk", "--target", ...targets];
  if (!release) cli.push("--debug");
  const first = await run("pnpm", cli, APP);
  if (first.code !== 0) {
    if (process.platform !== "win32" || !first.text.includes(SYMLINK_REFUSED)) process.exit(first.code);
    console.log("\nandroid build: symlinks are not allowed here; copying the libraries and running Gradle.");
    const profile = release ? "release" : "debug";
    for (const t of targets) {
      const { triple, abi } = TARGETS[t];
      const from = join(TAURI, "target", triple, profile, LIB);
      if (!existsSync(from)) {
        console.error(`android build: ${from} is missing, so cargo did not finish.`);
        process.exit(first.code);
      }
      const to = join(ANDROID, "app", "src", "main", "jniLibs", abi);
      mkdirSync(to, { recursive: true });
      copyFileSync(from, join(to, LIB));
    }
    // Absolute and quoted: cmd.exe (spawn's shell on Windows) may not search the working directory.
    const gradle = process.platform === "win32" ? `"${join(ANDROID, "gradlew.bat")}"` : "./gradlew";
    const second = await run(gradle, ["--no-daemon", ...gradleArgs(targets, release)], ANDROID);
    if (second.code !== 0) process.exit(second.code);
  }
  const out = apks(join(ANDROID, "app", "build", "outputs", "apk"));
  console.log(`\nandroid build: ${out.length} APK(s)`);
  for (const path of out)
    console.log(`  ${path} (${(statSync(path).size / 1048576).toFixed(1)} MiB, ${apkSigning(path)})`);
}

if (process.argv[1] !== undefined && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  void main(process.argv.slice(2));
}
