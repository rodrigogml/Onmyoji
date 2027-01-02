package org.onmyoji.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.security.MessageDigest

class UpdatePolicyTest {
    private val origin = "https://example.org:8443"
    private val installed = AppIdentity("org.onmyoji.test", 25, "1.0.5", "a".repeat(64))
    private val payload = "teste".toByteArray()
    private fun manifest() = JSONObject()
        .put("version", "1.0.6").put("versionCode", 26).put("applicationId", installed.applicationId)
        .put("file", "App-1.0.6.apk").put("origin", origin).put("notes", "Alterações")
        .put("bytes", payload.size).put("sha256", MessageDigest.getInstance("SHA-256").digest(payload).hex())
        .put("certificateSha256", installed.certificate)
    private fun parse(json: JSONObject) = UpdatePackage.parse(json, origin, installed)

    @Test fun acceptsOnlyNewerVersionCodesAndAuthenticOrigin() {
        assertTrue(BuildConfig.DIRECT_UPDATE)
        assertTrue(Panel.fixed)
        assertNotNull(Panel.canonical(BuildConfig.PANEL_ORIGIN))
        val pkg = requireNotNull(parse(manifest()))
        assertEquals("1.0.6", pkg.app.version)
        assertNull(parse(manifest().put("versionCode", 25)))
        assertNull(parse(manifest().put("versionCode", 24)))
        val bad = listOf("versionCode" to "26", "versionCode" to 26.1, "applicationId" to "org.different",
            "certificateSha256" to "f".repeat(64), "origin" to "http://example.org:8443",
            "origin" to "https://example.org", "origin" to "$origin/path", "origin" to "https://other.org:8443",
            "file" to "../App-1.0.6.apk", "file" to "App-1.0.7.apk", "version" to "01.2.3",
            "bytes" to 0, "bytes" to Long.MAX_VALUE, "sha256" to "g".repeat(64))
        for ((name, value) in bad) assertThrows(name, IllegalArgumentException::class.java) {
            parse(manifest().put(name, value))
        }
    }

    @Test fun comparesTheApkToTheInstalledIdentityAndTheManifest() {
        val pkg = requireNotNull(parse(manifest()))
        val archive = installed.copy(version = "1.0.6", code = 26)
        pkg.verifyArchive(archive, installed)
        for (change in listOf(installed, archive.copy(version = "2.0.0"), archive.copy(applicationId = "org.other"),
            archive.copy(code = 27), archive.copy(certificate = "b".repeat(64)))) {
            assertThrows(IllegalArgumentException::class.java) { pkg.verifyArchive(change, installed) }
        }
        assertThrows(IllegalArgumentException::class.java) { pkg.verifyArchive(archive, archive) }
    }

    @Test fun verifiesEveryByteAndAllowsAnInterruptionBeforeWriting() {
        val pkg = requireNotNull(parse(manifest()))
        val out = ByteArrayOutputStream()
        pkg.copyVerified(payload.inputStream(), out) {}
        assertArrayEquals(payload, out.toByteArray())
        for (bad in listOf(payload + 1.toByte(), payload.copyOf(2), "outro".toByteArray())) {
            assertThrows(IllegalArgumentException::class.java) { pkg.copyVerified(bad.inputStream(), null) {} }
        }
        out.reset()
        assertThrows(UpdateDeferred::class.java) {
            pkg.copyVerified(payload.inputStream(), out) { throw UpdateDeferred() }
        }
        assertEquals(0, out.size())
    }

    @Test fun neverRequestsAutomaticInstallByDefault() {
        assertEquals(UpdateMode.WIFI, UpdateMode.read(null))
        assertEquals(UpdateMode.WIFI, UpdateMode.read("invalid"))
        for (wifi in listOf(true, false)) {
            for (idle in listOf(true, false)) {
                for (permitted in listOf(true, false)) {
                    fun plan(mode: UpdateMode, cached: Boolean = false) =
                        mode.backgroundPlan(wifi, idle, permitted, cached)
                    assertEquals(UpdateStep.NONE, plan(UpdateMode.MANUAL))
                    assertEquals(UpdateStep.NOTIFY, plan(UpdateMode.NOTIFY))
                    assertEquals(if (wifi) UpdateStep.DOWNLOAD else UpdateStep.NOTIFY, plan(UpdateMode.WIFI))
                    assertEquals(UpdateStep.OFFER, plan(UpdateMode.WIFI, true))
                    assertEquals(if (idle && permitted) UpdateStep.INSTALL else UpdateStep.DOWNLOAD,
                        plan(UpdateMode.AUTO))
                }
            }
        }
    }
}
