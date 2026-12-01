plugins { id("com.android.application") }

// Signing: CI passes the keystore through environment variables (a GitHub secret), so every build
// has the same signature and the Shield can install updates over the old app.
val ksFile = System.getenv("TV_KEYSTORE_FILE")

android {
    namespace = "com.raviudeshi.oscarstv"
    compileSdk = 34
    defaultConfig {
        applicationId = "com.raviudeshi.oscarstv"
        minSdk = 26          // home screen channels need Android 8 (the 2017 Shield runs 9 or 11)
        targetSdk = 34
        versionCode = (System.getenv("GITHUB_RUN_NUMBER") ?: "1").toInt()
        versionName = "1.0." + (System.getenv("GITHUB_RUN_NUMBER") ?: "0")
    }
    signingConfigs {
        if (ksFile != null) create("release") {
            storeFile = file(ksFile)
            storePassword = System.getenv("TV_KEYSTORE_PASSWORD")
            keyAlias = System.getenv("TV_KEY_ALIAS") ?: "oscarstv"
            keyPassword = System.getenv("TV_KEYSTORE_PASSWORD")
        }
    }
    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = if (ksFile != null) signingConfigs.getByName("release") else signingConfigs.getByName("debug")
        }
    }
    lint { checkReleaseBuilds = false }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
