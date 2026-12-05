import java.util.Properties
import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("rust")
}

val tauriProperties = Properties().apply {
    val propFile = file("tauri.properties")
    if (propFile.exists()) {
        propFile.inputStream().use { load(it) }
    }
}

// Release signing (apps/veyltrace/README.md, "Signing"; #685 Phase 3, decision 9): the upload
// keystore from the environment (VEYLTRACE_ANDROID_KEYSTORE, VEYLTRACE_ANDROID_KEYSTORE_PASSWORD,
// VEYLTRACE_ANDROID_KEY_ALIAS, optional VEYLTRACE_ANDROID_KEY_PASSWORD, which defaults to the store
// password), else from gen/android/keystore.properties (storeFile, storePassword, keyAlias, optional
// keyPassword; keystore.properties.example shows the shape). The keystore, its passwords and
// keystore.properties stay out of git (gen/android/.gitignore, AGENTS Never 6). Without a complete
// set the release APK is built unsigned, as before, and only the debug APK installs. Passwords are
// never printed; a trailing newline (from a password file) is dropped.
val keystoreProperties = Properties().apply {
    val propFile = rootProject.file("keystore.properties")
    if (propFile.exists()) {
        propFile.inputStream().use { load(it) }
    }
}

fun signingValue(env: String, property: String): String? =
    (System.getenv(env)?.takeIf { it.isNotEmpty() } ?: keystoreProperties.getProperty(property))
        ?.trimEnd('\r', '\n')
        ?.takeIf { it.isNotEmpty() }

val releaseStoreFile = signingValue("VEYLTRACE_ANDROID_KEYSTORE", "storeFile")
val releaseStorePassword = signingValue("VEYLTRACE_ANDROID_KEYSTORE_PASSWORD", "storePassword")
val releaseKeyAlias = signingValue("VEYLTRACE_ANDROID_KEY_ALIAS", "keyAlias")
val releaseKeyPassword = signingValue("VEYLTRACE_ANDROID_KEY_PASSWORD", "keyPassword") ?: releaseStorePassword
val releaseSigned = releaseStoreFile != null && releaseStorePassword != null && releaseKeyAlias != null
// Half a configuration is a mistake, not a request for an unsigned APK: say which names are missing.
val missingSigning = listOf(
    "VEYLTRACE_ANDROID_KEYSTORE (storeFile)" to releaseStoreFile,
    "VEYLTRACE_ANDROID_KEYSTORE_PASSWORD (storePassword)" to releaseStorePassword,
    "VEYLTRACE_ANDROID_KEY_ALIAS (keyAlias)" to releaseKeyAlias,
).filter { it.second == null }.map { it.first }
// Only a release build needs it: a debug build or an IDE sync with a half-filled keystore.properties
// still works (#685 Phase 3 review).
val buildsRelease = gradle.startParameter.taskNames.any { it.contains("Release", ignoreCase = true) }
if (missingSigning.size in 1..2 && buildsRelease) {
    throw GradleException("Android release signing is only partly set up; missing: ${missingSigning.joinToString(", ")}")
}

android {
    compileSdk = 37
    namespace = "dev.veyltrace.console"
    if (releaseSigned) {
        signingConfigs {
            create("release") {
                // Relative paths are relative to gen/android, as before.
                storeFile = rootProject.file(releaseStoreFile!!)
                storePassword = releaseStorePassword
                keyAlias = releaseKeyAlias
                keyPassword = releaseKeyPassword
            }
        }
    }
    defaultConfig {
        // Release too: the phone app reaches a LAN gateway over http (res/xml/network_security_config.xml).
        manifestPlaceholders["usesCleartextTraffic"] = "true"
        applicationId = "dev.veyltrace.console"
        minSdk = 24
        targetSdk = 37
        versionCode = tauriProperties.getProperty("tauri.android.versionCode", "1").toInt()
        versionName = tauriProperties.getProperty("tauri.android.versionName", "1.0")
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }
    buildTypes {
        getByName("debug") {
            manifestPlaceholders["usesCleartextTraffic"] = "true"
            isDebuggable = true
            isJniDebuggable = true
            isMinifyEnabled = false
            packaging {
                jniLibs.keepDebugSymbols.add("*/arm64-v8a/*.so")
                jniLibs.keepDebugSymbols.add("*/armeabi-v7a/*.so")
                jniLibs.keepDebugSymbols.add("*/x86/*.so")
                jniLibs.keepDebugSymbols.add("*/x86_64/*.so")
            }
        }
        getByName("release") {
            if (releaseSigned) {
                signingConfig = signingConfigs.getByName("release")
            }
            optimization {
               enable = true
            }
            proguardFiles(
                *fileTree(".") {
                  include("**/*.pro")
                  exclude("build/**")
                }.files.toTypedArray()
            )
        }
    }
    compileOptions {
        // 17, not the template's 1.8: AGP 9 deprecates 1.8 source/target, and D8 desugars 17
        // bytecode for minSdk 24.
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures {
        buildConfig = true
    }
}

kotlin {
    compilerOptions {
        jvmTarget = JvmTarget.JVM_17
    }
}

rust {
    rootDirRel = "../../../"
}

dependencies {
    // #685: the Android QR scanner (ScannerPlugin.kt) decodes CameraX frames with zxing-cpp
    // (Apache-2.0). Google ML Kit, which tauri-plugin-barcode-scanner uses on Android, reported
    // telemetry through Google Play services, so that plugin is iOS-only (Cargo.toml) and the APK
    // holds no Play services, ML Kit or Firebase code. Lead decision; ADR 20261204-ak-connections-and-security.
    implementation("io.github.zxing-cpp:android:3.0.2")
    implementation("androidx.camera:camera-core:1.5.2")
    implementation("androidx.camera:camera-camera2:1.5.2")
    implementation("androidx.camera:camera-lifecycle:1.5.2")
    implementation("androidx.camera:camera-view:1.5.2")
    implementation("androidx.webkit:webkit:1.14.0")
    implementation("androidx.appcompat:appcompat:1.7.1")
    implementation("androidx.activity:activity-ktx:1.10.1")
    implementation("com.google.android.material:material:1.12.0")
    implementation("androidx.lifecycle:lifecycle-process:2.10.0")
    testImplementation("junit:junit:4.13.2")
    androidTestImplementation("androidx.test.ext:junit:1.1.4")
    androidTestImplementation("androidx.test:runner:1.5.2")
    androidTestImplementation("androidx.test.espresso:espresso-core:3.5.0")
    // Test only, never in the APK: Java ZXing draws the QR code that ScannerDecodeTest decodes.
    androidTestImplementation("com.google.zxing:core:3.5.4")
}

apply(from = file("tauri.build.gradle.kts"))
