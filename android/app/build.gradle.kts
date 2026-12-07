// AGP 9 compiles Kotlin itself. Applying org.jetbrains.kotlin.android alongside it
// fails at apply time with "Cannot add extension with name 'kotlin'", because both
// want to own that extension -- so the Kotlin plugin is not listed, and the
// `kotlin { }` block below is AGP's own.
plugins {
    alias(libs.plugins.android.application)
}

// Where the reader's own files are, and where they are staged into the APK. Both
// are plain Files because the Android source-set API will not take a Provider.
val readerRoot = rootProject.layout.projectDirectory.dir("..")
val readerAssetsDir = layout.buildDirectory.dir("readerAssets").get().asFile

android {
    namespace = "house.bookreader"
    compileSdk = 36

    defaultConfig {
        applicationId = "house.bookreader"
        minSdk = 24
        targetSdk = 36
        versionCode = 1
        versionName = "0.1"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    // The reader's own pages and fonts are COPIED IN AT BUILD TIME from the one copy
    // in the repository, never duplicated here. They are the same bytes the desktop
    // serves, which is the whole claim this app rests on: a second copy would drift,
    // and the drift would show as the phone being a version behind for no visible
    // reason. See copyReaderAssets below.
    // A plain File, resolved now. The Android source-set API refuses a Provider --
    // "It is not possible for Android Studio to determine if the Provider points to
    // a directory that contains generated or static files" -- so the path is
    // settled at configuration time and the task below fills it before preBuild.
    sourceSets["main"].assets.srcDir(readerAssetsDir)
}

// Top level, not inside android { }: both the Kotlin plugin and AGP want to own an
// extension called `kotlin`, and nesting it is "Cannot add extension with name
// 'kotlin'" rather than anything about the setting itself.
kotlin {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
    }
}

val copyReaderAssets = tasks.register<Copy>("copyReaderAssets") {
    description = "Bring web/ and fonts/ in from the reader, at the paths it asks for them by"
    // /static/app.css -> assets/static/app.css, matching reader/server.py's route
    // table exactly, so not one URL in the pages has to change.
    from(readerRoot.dir("web")) { into("static") }
    from(readerRoot.dir("fonts")) { into("fonts") }
    into(readerAssetsDir)
}

tasks.named("preBuild") { dependsOn(copyReaderAssets) }

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.appcompat)
    implementation(libs.androidx.activity)
    implementation(libs.androidx.webkit)
    implementation(libs.androidx.documentfile)
    // Java's own ZipFile cannot open a file descriptor, and the Storage Access
    // Framework hands out nothing else. This one takes a SeekableByteChannel, which
    // a descriptor does give -- so a 1.7 GB library is read in place rather than
    // copied into the app first.
    implementation(libs.commons.compress)
}
