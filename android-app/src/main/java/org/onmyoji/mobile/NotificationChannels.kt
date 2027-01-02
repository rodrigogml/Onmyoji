package org.onmyoji.mobile

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.provider.Settings
import androidx.core.app.NotificationCompat
import org.json.JSONObject

internal object NotificationChannels {
    const val CALLS = "calls"
    const val CONVERSATIONS = "conversations"
    const val EVENTS = "events"
    private const val ROUTE = "/api/conversations/notifications"
    private val names = mapOf(CALLS to "Ligações", CONVERSATIONS to "Conversas", EVENTS to "Eventos")
    private val deviceId = Regex("[a-f0-9]{32}")
    private val conversationId = Regex("[a-zA-Z0-9_-]{16,64}")
    private val noticeId = Regex("[a-zA-Z0-9_-]{24}")

    private fun manager(context: Context) = requireNotNull(context.getSystemService(NotificationManager::class.java))

    fun ensure(context: Context) {
        val manager = manager(context)
        manager.createNotificationChannels(names.map { (id, title) ->
            NotificationChannel(id, title, NotificationManager.IMPORTANCE_DEFAULT)
        })
    }

    fun settings(context: Context, channel: String) {
        require(channel in names)
        context.startActivity(Intent(Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS)
            .putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)
            .putExtra(Settings.EXTRA_CHANNEL_ID, channel))
    }

    fun allowed(context: Context) = manager(context).areNotificationsEnabled()
    private fun prefs(context: Context) = context.getSharedPreferences("notifications", Context.MODE_PRIVATE)

    fun register(context: Context, device: String) {
        require(device.isEmpty() || deviceId.matches(device))
        prefs(context).edit().putString("device", device).apply()
    }

    fun post(context: Context, kind: String, id: String, conversation: String?) {
        require(kind == CONVERSATIONS || kind == EVENTS)
        if (conversation != null) require(conversationId.matches(conversation))
        if (!allowed(context)) return
        if (Build.VERSION.SDK_INT >= 33 &&
            context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return
        val destination = Intent(context, MainActivity::class.java).apply {
            action = "org.onmyoji.mobile.NOTICE"
            putExtra("conversation", conversation)
            addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            setIdentifier(id)
        }
        val open = PendingIntent.getActivity(context, 0, destination,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val notification = NotificationCompat.Builder(context, kind)
            .setSmallIcon(R.drawable.ic_radio)
            .setContentTitle(context.getString(R.string.panel_brand))
            .setContentText(if (conversation != null) "Uma nova conversa está disponível." else "Você recebeu um aviso.")
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setLocalOnly(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(open).setAutoCancel(true).build()
        manager(context).notify(id, 1, notification)
    }

    // A página consulta em primeiro plano. Durante a ligação o serviço assume a mesma fila.
    suspend fun poll(context: Context, api: RadioApi) {
        val device = prefs(context).getString("device", null)?.takeIf(deviceId::matches) ?: return
        if (!allowed(context)) return
        val request = JSONObject().put("device", device)
        val result = api.post(ROUTE, request.put("action", "claim"))
        if (device != prefs(context).getString("device", null)) return
        if (!result.optBoolean("registered")) {
            register(context, "")
            return
        }
        val items = result.optJSONArray("items") ?: return
        for (index in 0 until items.length()) {
            val item = items.getJSONObject(index)
            val id = item.optString("id").takeIf(noticeId::matches) ?: continue
            when (item.optString("kind")) {
                "email.received" -> item.optString("conversation").takeIf(conversationId::matches)?.let {
                    post(context, CONVERSATIONS, id, it)
                }
                "test" -> post(context, EVENTS, id, null)
            }
        }
        result.optString("ticket").takeIf { it.isNotBlank() && !result.isNull("ticket") }?.let {
            api.post(ROUTE, request.put("action", "ack").put("ticket", it))
        }
    }
}
