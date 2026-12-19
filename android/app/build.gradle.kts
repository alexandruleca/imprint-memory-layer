// The Android app: a Kotlin shell around Istaryo's own Python sync core,
// embedded with Chaquopy (decision 2 of Feature T-qyb18, settled by the
// spike T-cx0ya; see docs/evidence/2026-12-19-android-spike.md).
plugins {
    id("com.android.application")
    id("com.chaquo.python")
}

// Include Python and the built-in skills, never the dashboard's Node modules.
val repoRoot = rootDir.parentFile
val istaryoPython = tasks.register<Sync>("syncIstaryoPython") {
    from(repoRoot.resolve("imprint")) {
        include("**/*.py", "builtin_skills/**/*.md")
        exclude("ui/**", "**/__pycache__/**")
    }
    into(layout.buildDirectory.dir("generated/istaryo-python/imprint"))
}

// Expose only the phone route and its immutable bundles. Declare the output
// through the variant API so packaging and lint both wait for the export.
abstract class DashboardAssetsTask : DefaultTask() {
    @get:InputDirectory abstract val export: DirectoryProperty
    @get:OutputDirectory abstract val output: DirectoryProperty
    @get:Inject abstract val files: FileSystemOperations

    @TaskAction fun copyDashboard() {
        check(export.file("satellite/index.html").get().asFile.isFile) { "Run make dashboard-build first" }
        files.sync {
            from(export) { include("satellite/index.html") }
            // aapt omits directories starting with an underscore. DashboardAssets
            // maps Next's public /_next/static/... addresses to static/... here.
            from(export.dir("_next")) { include("static/**"); exclude("**/*.map") }
            into(output)
        }
    }
}

androidComponents.onVariants { variant ->
    val dashboard = tasks.register<DashboardAssetsTask>("syncDashboardFor${variant.name.replaceFirstChar { it.uppercase() }}") {
        export.set(repoRoot.resolve("imprint/ui/out"))
    }
    variant.sources.assets?.addGeneratedSourceDirectory(dashboard, DashboardAssetsTask::output)
}

dependencies {
    implementation("androidx.activity:activity:1.9.0")
    implementation("androidx.work:work-runtime:2.9.1")
    implementation("com.journeyapps:zxing-android-embedded:4.3.0")
    testImplementation("junit:junit:4.13.2")
}

android {
    namespace = "com.istaryo.satellite"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.istaryo.satellite"
        minSdk = 30  // BiometricPrompt with BIOMETRIC_STRONG or DEVICE_CREDENTIAL
        targetSdk = 36
        versionCode = 1
        versionName = "0.0.1-dev"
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
        extractPackages("imprint.builtin_skills")
        // buildPython: a python3.13 on PATH (Chaquopy finds it), or -PbuildPython=/path/to/python3.13.
        (findProperty("buildPython") as String?)?.let { buildPython(it) }
        pip {
            // What the sync core imports beyond the standard library: SPAKE2 and
            // AES-GCM/HKDF (cryptography, from Chaquopy's Android wheels) and the
            // relay's WebSocket. Nothing that pulls Qdrant, numpy or llama.cpp.
            install("cryptography==42.0.8")
            install("spake2==0.9")
            install("websockets==17.3")
            install("PyYAML==6.0.3")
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
