plugins {
    id("com.android.application") version "8.13.1"
    id("org.jetbrains.kotlin.android") version "2.2.20"
}

layout.buildDirectory.set(file("../tmp/android/build"))
val panelIcon by tasks.registering(Sync::class) {
    from("../webui/public/assets/pwa-icon-512.png") {
        into("drawable-nodpi")
        rename { "onmyoji_seal.png" }
    }
    into(layout.buildDirectory.dir("generated/panelIcon"))
}
tasks.named("preBuild") { dependsOn(panelIcon) }
android {
    namespace = "org.onmyoji.mobile"
    compileSdk = 36
    defaultConfig {
        applicationId = "org.onmyoji.mobile"
        minSdk = 29
        targetSdk = 36
        versionCode = 1
        versionName = "1.0.0"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        ndk.abiFilters += setOf("arm64-v8a", "armeabi-v7a", "x86", "x86_64")
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    sourceSets["main"].assets.srcDir("../tmp/android/assets")
    sourceSets["main"].res.srcDir(layout.buildDirectory.dir("generated/panelIcon"))
    packaging.resources.excludes += listOf("META-INF/AL2.0", "META-INF/LGPL2.1")
    buildFeatures { buildConfig = true }
    buildTypes {
        getByName("debug") { buildConfigField("boolean", "CAR", "true") }
        getByName("release") { buildConfigField("boolean", "CAR", "false") }
        create("pilot") {
            initWith(getByName("release"))
            buildConfigField("boolean", "CAR", "true")
            matchingFallbacks += "release"
        }
    }
    sourceSets["pilot"].apply {
        java.srcDir("src/debug/java")
        res.srcDir("src/debug/res")
        manifest.srcFile("src/debug/AndroidManifest.xml")
    }
    configurations["pilotImplementation"].extendsFrom(configurations["debugImplementation"])
}
kotlin {
    compilerOptions.jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
}
dependencies {
    implementation("androidx.core:core-ktx:1.17.0")
    implementation("androidx.activity:activity-ktx:1.10.1")
    implementation("androidx.core:core-telecom:1.0.0")
    debugImplementation("androidx.car.app:app:1.7.0")
    debugImplementation("androidx.car.app:app-projected:1.7.0")
    debugImplementation("androidx.lifecycle:lifecycle-livedata-core:2.8.1")
    implementation("androidx.webkit:webkit:1.14.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("com.alphacephei:vosk-android:0.3.75@aar")
    implementation("net.java.dev.jna:jna:5.18.1@aar")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.test:rules:1.6.1")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
}
