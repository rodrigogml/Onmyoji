import java.time.LocalDate

plugins {
    id("com.android.application") version "8.13.1"
    id("org.jetbrains.kotlin.android") version "2.2.20"
}

layout.buildDirectory.set(file("../tmp/android/build"))
// O Android ordena atualizações por versionCode. A versão visível segue o ciclo do app.
val appVersion = providers.gradleProperty("onmyojiAppVersion")
    .orElse(providers.fileContents(layout.projectDirectory.file("version.txt")).asText.map { it.trim() }).get()
require(Regex("""(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}""").matches(appVersion))
val versionSource = providers.fileContents(layout.projectDirectory.file(
    "../onmyoji-daemon/src/onmyoji_daemon/state_layout.py")).asText.get()
val productVersion = Regex("""(?m)^SETUP_VERSION\s*=\s*"([0-9]{4}\.[0-9]{2}\.[0-9]{2}\.[0-9]+)"\s*$""")
    .find(versionSource)?.groupValues?.get(1) ?: error("SETUP_VERSION inválida")
val versionDate = LocalDate.parse(productVersion.substringBeforeLast('.').replace('.', '-'))
val revision = productVersion.substringAfterLast('.').toInt()
require(revision in 0..9999)
val productCode = (versionDate.toEpochDay() - LocalDate.of(2020, 1, 1).toEpochDay()) * 10000 + revision + 1
require(productCode in 1L..2100000000L)
val instanceId = providers.gradleProperty("instanceId").orNull
val instanceOrigin = providers.gradleProperty("instanceOrigin").orNull
if (instanceId != null) {
    require(Regex("org[.]onmyoji[.]shikigami[.]s[a-f0-9]{32}").matches(instanceId))
    require(Regex("https://[a-z0-9.\\[\\]:-]+").matches(requireNotNull(instanceOrigin)))
}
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
        applicationId = instanceId ?: "org.onmyoji.mobile"
        minSdk = 29
        targetSdk = 36
        versionCode = if (instanceId != null) providers.gradleProperty("instanceCode").get().toInt()
            else productCode.toInt()
        versionName = appVersion
        buildConfigField("String", "PANEL_ORIGIN", "\"${instanceOrigin.orEmpty()}\"")
        buildConfigField("boolean", "DIRECT_UPDATE", "false")
        buildConfigField("boolean", "CAR", "false")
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
    if (instanceId != null) {
        for (channel in listOf("instance", "store")) {
            buildTypes.create(channel) {
                initWith(buildTypes.getByName("pilot"))
                if (channel == "store") applicationIdSuffix = ".play"
                buildConfigField("boolean", "DIRECT_UPDATE", (channel == "instance").toString())
            }
            sourceSets[channel].apply {
                java.srcDir("src/debug/java")
                res.srcDirs("src/debug/res", "src/brand/res")
                if (channel == "store") manifest.srcFile("src/debug/AndroidManifest.xml")
            }
            configurations["${channel}Implementation"].extendsFrom(configurations["debugImplementation"])
        }
    }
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
