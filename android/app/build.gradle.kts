// The Android app: a Kotlin shell around Istaryo's own Python sync core,
// embedded with Chaquopy (decision 2 of Feature T-qyb18, settled by the
// spike T-cx0ya; see docs/evidence/2026-12-19-android-spike.md).
plugins {
    id("com.android.application")
    id("com.chaquo.python")
}

// The repository's Python package, copied without the dashboard (imprint/ui,
// Node modules and its build) and without anything that is not Python source.
val repoRoot = rootDir.parentFile
val istaryoPython = tasks.register<Sync>("syncIstaryoPython") {
    from(repoRoot.resolve("imprint")) {
        include("**/*.py")
        exclude("ui/**", "**/__pycache__/**")
    }
    into(layout.buildDirectory.dir("generated/istaryo-python/imprint"))
}

android {
    namespace = "com.istaryo.satellite"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.istaryo.satellite"
        minSdk = 24  // Chaquopy's floor
        targetSdk = 36
        versionCode = 1
        versionName = "0.0.1-spike"
    }

    // One APK per ABI: x86_64 runs on the emulator, arm64-v8a is the target.
    flavorDimensions += "abi"
    productFlavors {
        create("arm64") {
            dimension = "abi"
            ndk { abiFilters += "arm64-v8a" }
        }
        create("x86_64") {
            dimension = "abi"
            ndk { abiFilters += "x86_64" }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            // The spike installs its release build with the debug key; Android 09 adds real signing.
            signingConfig = signingConfigs.getByName("debug")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    packaging {
        // Native libraries stay uncompressed and 16 KB aligned (Android 15+ page size).
        jniLibs { useLegacyPackaging = false }
    }
}

chaquopy {
    defaultConfig {
        version = "3.13"
        // buildPython: a python3.13 on PATH (Chaquopy finds it), or -PbuildPython=/path/to/python3.13.
        (findProperty("buildPython") as String?)?.let { buildPython(it) }
        pip {
            // What the sync core imports beyond the standard library: SPAKE2 and
            // AES-GCM/HKDF (cryptography, from Chaquopy's Android wheels) and the
            // relay's WebSocket. Nothing that pulls Qdrant, numpy or llama.cpp.
            install("cryptography==42.0.8")
            install("spake2==0.9")
            install("websockets==17.3")
        }
    }
    sourceSets {
        getByName("main") {
            srcDir(istaryoPython.map { it.destinationDir.parentFile })
        }
    }
}

// Chaquopy's merge tasks read the copied package.
tasks.configureEach {
    if (name.startsWith("merge") && name.endsWith("PythonSources")) {
        dependsOn(istaryoPython)
    }
}
