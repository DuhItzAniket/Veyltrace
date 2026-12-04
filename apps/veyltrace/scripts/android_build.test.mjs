// node --test scripts/  (pnpm test): the Gradle fallback of the Android build asks for the same
// flavor and ABI list as `tauri android build`, and never re-runs the rust build tasks; the release
// signing it reports matches what Gradle reads.
import assert from "node:assert/strict";
import { test } from "node:test";

import { TARGETS, apkSigning, gradleArgs, parseArgs, signingSource } from "./android_build.mjs";

test("signing comes from the environment, keystore.properties or both, as Gradle reads it", () => {
  const env = {
    VEYLTRACE_ANDROID_KEYSTORE: "C:/keys/upload.jks",
    VEYLTRACE_ANDROID_KEYSTORE_PASSWORD: "p",
    VEYLTRACE_ANDROID_KEY_ALIAS: "upload",
  };
  const file = "# comment\nstoreFile=/k/upload.jks\nstorePassword = p\nkeyAlias: upload\n";
  assert.equal(signingSource(env, ""), "environment");
  assert.equal(signingSource({}, file), "keystore.properties");
  assert.equal(
    signingSource({ VEYLTRACE_ANDROID_KEY_ALIAS: "other" }, file),
    "environment and keystore.properties",
  );
  assert.equal(signingSource({}, ""), "none");
  assert.equal(signingSource({ VEYLTRACE_ANDROID_KEYSTORE: "" }, undefined), "none"); // empty = unset
  assert.equal(signingSource({ VEYLTRACE_ANDROID_KEYSTORE: "C:/keys/upload.jks" }, ""), "partial");
  assert.equal(signingSource({}, "storeFile=/k/upload.jks\nstorePassword=\nkeyAlias=upload\n"), "partial");
  // Commented-out settings (as in keystore.properties.example's optional line) are not read.
  assert.equal(signingSource({}, "#storeFile=/k\n!keyAlias=a\n"), "none");
});

test("each APK says how it is signed, from AGP's file name", () => {
  assert.equal(
    apkSigning("out/apk/arm64/release/app-arm64-release-unsigned.apk"),
    "unsigned: it does not install",
  );
  assert.equal(apkSigning("out\\apk\\arm64\\release\\app-arm64-release.apk"), "signed with the release key");
  assert.equal(apkSigning("out/apk/arm64/debug/app-arm64-debug.apk"), "signed with the debug key");
  assert.equal(apkSigning("out/apk/androidTest/arm64/debug/app-arm64-debug-androidTest.apk"), "signed with the debug key");
});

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
