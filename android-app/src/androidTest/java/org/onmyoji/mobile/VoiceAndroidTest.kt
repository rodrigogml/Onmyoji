package org.onmyoji.mobile

import android.Manifest
import android.app.NotificationManager
import android.content.ComponentName
import android.content.pm.ServiceInfo
import android.os.Build
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.rule.GrantPermissionRule
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

/** Emulador descartável sem áudio de entrada. Nunca usar a conta ou a instância do operador. */
@RunWith(AndroidJUnit4::class)
class VoiceAndroidTest {
    @get:Rule val microphone = GrantPermissionRule.grant(Manifest.permission.RECORD_AUDIO)
    private val runner = InstrumentationRegistry.getInstrumentation()
    private val context = runner.targetContext

    @Test fun installedServiceDeclaresCallAndMicrophone() {
        val service = context.packageManager.getServiceInfo(ComponentName(context, VoiceService::class.java), 0)
        assertFalse(service.exported)
        val modes = service.foregroundServiceType
        assertTrue(modes and ServiceInfo.FOREGROUND_SERVICE_TYPE_PHONE_CALL != 0)
        if (Build.VERSION.SDK_INT >= 30)
            assertTrue(modes and ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE != 0)
    }

    @Test fun channelsAndRealOfflineDecoder() {
        assumeTrue(Build.HARDWARE in listOf("ranchu", "goldfish"))
        val events = LinkedBlockingQueue<SpeechEvent>()
        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            scenario.onActivity {
                val notifications = it.getSystemService(NotificationManager::class.java)
                for (id in listOf("calls", "conversations", "events")) assertNotNull(notifications.getNotificationChannel(id))
            }
            val mic = VoiceCapture(context, VoiceConfig(), 10) { events.add(it) }
            try {
                runner.runOnMainSync { mic.start() }
                assertEquals(SpeechEvent.Ready, events.poll(60, TimeUnit.SECONDS))
                runner.runOnMainSync { mic.pause() }
                assertEquals(SpeechEvent.Paused, events.poll(5, TimeUnit.SECONDS))
                runner.runOnMainSync { mic.resume() }
                assertEquals(SpeechEvent.Ready, events.poll(5, TimeUnit.SECONDS))
                runner.runOnMainSync { mic.cancel() }
                assertEquals(SpeechEvent.Cancelled, events.poll(5, TimeUnit.SECONDS))
            } finally {
                runner.runOnMainSync { mic.stop() }
            }
        }
    }
}
