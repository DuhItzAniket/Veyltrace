// node --test scripts/  (pnpm test): the Gradle fallback of the Android build asks for the same
// flavor and ABI list as `tauri android build`, and never re-runs the rust build tasks.
import assert from "node:assert/strict";
import { test } from "node:test";

import { TARGETS, gradleArgs, parseArgs } from "./android_build.mjs";

test("one target assembles its ABI flavor and skips its rust task", () => {
  assert.deepEqual(gradleArgs(["aarch64"], false), ["assembleArm64Debug", "-x", "rustBuildArm64Debug"]);
  assert.deepEqual(gradleArgs(["x86_64"], true), ["assembleX86_64Release", "-x", "rustBuildX86_64Release"]);
});

test("several targets assemble the universal flavor with the CLI's ABI list properties", () => {
  assert.deepEqual(gradleArgs(["aarch64", "armv7"], false), [
    "assembleUniversalDebug",
    "-PabiList=arm64-v8a,armeabi-v7a",
    "-ParchList=arm64,arm",
    "-PtargetList=aarch64,armv7",
    "-x",
    "rustBuildArm64Debug",
    "-x",
    "rustBuildArmDebug",
  ]);
});

test("arguments: debug arm64 by default, unknown targets refused", () => {
  assert.deepEqual(parseArgs([]), { release: false, targets: ["aarch64"] });
  assert.deepEqual(parseArgs(["--release", "--target", "aarch64,i686"]), {
    release: true,
    targets: ["aarch64", "i686"],
  });
  assert.throws(() => parseArgs(["--target", "mips"]), /unknown target mips/);
});

test("the target table matches the Gradle plugin's default lists (gen/android/buildSrc)", () => {
  assert.deepEqual(Object.keys(TARGETS), ["aarch64", "armv7", "i686", "x86_64"]);
  assert.deepEqual(Object.values(TARGETS).map((t) => t.abi), ["arm64-v8a", "armeabi-v7a", "x86", "x86_64"]);
  assert.deepEqual(Object.values(TARGETS).map((t) => t.arch), ["arm64", "arm", "x86", "x86_64"]);
});
