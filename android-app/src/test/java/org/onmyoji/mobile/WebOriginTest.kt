package org.onmyoji.mobile

import org.junit.Assert.*
import org.junit.Test

class WebOriginTest {
    @Test fun installerUsesServerVersionAndRejectsPaths() {
        assertEquals("Onmyoji-2.10.3.apk", WebTransfers.installerName(
            "attachment; filename=\"Onmyoji-2.10.3.apk\""))
        for (name in listOf("../Onmyoji-1.0.1.apk", "Onmyoji-1.0.apk", "Onmyoji-01.0.1.apk", "Onmyoji-2.0.0.apk.exe")) {
            assertThrows(java.io.IOException::class.java) {
                WebTransfers.installerName("attachment; filename=\"$name\"")
            }
        }
    }

    @Test fun onlyThePanelInstallerOrConversationFilesCanBeSaved() {
        val origin = "https://painel.local:8443"
        val route = "/api/applications/android"
        assertEquals(BuildConfig.DIRECT_UPDATE || BuildConfig.PANEL_ORIGIN.isEmpty(),
            WebTransfers.allowedDownload(origin + route, origin))
        assertTrue(WebTransfers.allowedDownload(
            "$origin/api/conversations/0123456789abcdef/attachments/0123456789abcdef?download=1", origin))
        for (url in listOf("https://outro.local$route", "https://painel.local$route", "$origin$route?file=test",
            "$origin$route/other", "$origin/api/applications", "$origin/api/applications/other",
            "$origin/api/setup", "$origin/$route", "$origin$route#foo")) {
            assertFalse(url, WebTransfers.allowedDownload(url, origin))
        }
    }

    @Test fun configuredAddressIsAnHttpsOrigin() {
        assertEquals("https://painel.local", Panel.canonical("https://PAINEL.local:443/"))
        assertEquals("https://[::1]:8765", Panel.canonical("https://[::1]:8765/"))
        listOf("http://painel.local", "https://senha@painel.local", "https://painel.local/hub",
            "https://painel.local?secret", "https://painel.local/#x", "intent://painel.local",
            "https://painel.local/caminho/..", "https:////painel.local", "https://%70ainel.local",
            "https://painel.local\\@host").forEach { assertNull(it, Panel.canonical(it)) }
    }

    @Test fun onlyMainPanelReceivesCapabilities() {
        val origin = "https://painel.local:8080"
        assertTrue(Panel.panel("$origin/?section=conversas", origin))
        assertTrue(Panel.panel("$origin/index.php?section=audio", origin))
        assertTrue(Panel.trusted("$origin/api/conversations/123", origin))
        listOf("https://painel.local/", "https://painel.local.evil:8080", "https://painel.local:8080@evil/",
            "http://painel.local:8080/", "javascript:alert(1)", "file:///sdcard/painel",
            "$origin/assets/chat-diagram.html", "$origin/miniapp/", "$origin/api/conversations/123")
            .forEach { assertFalse(it, Panel.panel(it, origin)) }
    }
}
