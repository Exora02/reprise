// The Android app: Reprise's Python package runs inside the app (Chaquopy) and the interface is shown in a
// WebView. From the repository root, first:
//   uv build --wheel
//   uv export --frozen --no-dev --no-hashes --no-emit-project -o dist/android-requirements.txt
// then, in android/: ./gradlew assembleRelease
plugins {
    id("com.android.application")
    id("com.chaquo.python")
}

// One version for everything: the one in pyproject.toml.
val appVersion = Regex("""(?m)^version = "([^"]+)"""").find(rootProject.file("../pyproject.toml").readText())!!
    .groupValues[1]
val (major, minor, patch) = appVersion.split(".").map { part -> part.takeWhile { it.isDigit() }.toInt() }
val keystore: String? = System.getenv("REPRISE_KEYSTORE")  // set by the release workflow from GitHub secrets

android {
    namespace = "io.github.exora02.reprise"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.exora02.reprise"
        minSdk = 26
        targetSdk = 36
        versionName = appVersion
        versionCode = major * 10000 + minor * 100 + patch
        ndk {
            abiFilters += listOf("arm64-v8a", "x86_64")  // phones, and the emulator used to check the build
        }
    }

    signingConfigs {
        create("release") {
            if (keystore != null) {
                storeFile = file(keystore)
                storePassword = System.getenv("REPRISE_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("REPRISE_KEY_ALIAS")
                keyPassword = System.getenv("REPRISE_KEYSTORE_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            // Without the release key (a fork, a local build), the debug key: installable, but not as an update.
            signingConfig = signingConfigs.getByName(if (keystore != null) "release" else "debug")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

chaquopy {
    defaultConfig {
        version = "3.13"
        System.getenv("REPRISE_BUILD_PYTHON")?.let { buildPython(it) }
        pip {
            // The versions tested with the desktop builds (uv.lock), then Reprise itself.
            val requirements = rootProject.file("../dist/android-requirements.txt")
            val wheel = rootProject.file("../dist/reprise_music-$appVersion-py3-none-any.whl")
            check(requirements.exists() && wheel.exists()) { "Build the wheel and export the requirements first: see the top of this file" }
            install("-r", requirements.absolutePath)
            install(wheel.absolutePath)
        }
    }
}
