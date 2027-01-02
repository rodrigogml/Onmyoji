package org.onmyoji.mobile

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Test
import java.io.IOException

class InstanceTransferTest {
    @Test fun acceptsExactPrivateRoutesOnlyForDirectDistributions() {
        val origin = "https://painel.local:8443"
        val allowed = BuildConfig.DIRECT_UPDATE || BuildConfig.PANEL_ORIGIN.isEmpty()
        for (path in listOf("/api/applications/instance/apk", "/?section=android&api=android&view=bundle")) {
            assertEquals(allowed, WebTransfers.allowedDownload(origin + path, origin))
            assertFalse(WebTransfers.allowedDownload("https://painel.local$path", origin))
            assertFalse(WebTransfers.allowedDownload("$origin$path#x", origin))
            assertFalse(WebTransfers.allowedDownload("$origin$path?target=outro", origin))
        }
        assertFalse(WebTransfers.allowedDownload("$origin/api/applications/instance/manifest", origin))
    }

    @Test fun rejectsInstallerPathsAndBundleConfusion() {
        fun header(name: String) = "attachment; filename=\"$name\""
        val name = "Meu_app-1-1.5.7"
        assertEquals("$name.apk", WebTransfers.installerName(header("$name.apk"), true))
        assertEquals("$name.aab", WebTransfers.bundleName(header("$name.aab")))
        assertThrows(IOException::class.java) { WebTransfers.installerName(header("$name.apk")) }
        assertThrows(IOException::class.java) { WebTransfers.bundleName(header("$name.apk")) }
        for (bad in listOf("$name.aab", "../$name.apk", "$name.apk.exe", "A-01.2.3.apk", "a.apk")) {
            assertThrows(IOException::class.java) { WebTransfers.installerName(header(bad), true) }
        }
    }
}
