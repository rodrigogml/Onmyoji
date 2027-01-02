package org.onmyoji.mobile

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import java.io.File

private const val SESSION = "installer_session"
private const val VERSION = "installer_version"

internal fun installPackage(
    context: Context,
    apk: File,
    update: UpdatePackage,
    automatic: Boolean,
    guard: () -> Unit,
) {
    val installer = context.packageManager.packageInstaller
    val prefs = Updates.preferences(context)
    val previous = prefs.getInt(SESSION, -1)
    if (previous >= 0) runCatching { installer.abandonSession(previous) }
    val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
        setAppPackageName(context.packageName)
        setSize(update.bytes)
        if (Build.VERSION.SDK_INT >= 31) {
            setRequireUserAction(if (automatic) PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED
                else PackageInstaller.SessionParams.USER_ACTION_REQUIRED)
        }
    }
    guard()
    val id = installer.createSession(params)
    try {
        installer.openSession(id).use { session ->
            session.openWrite("base.apk", 0, update.bytes).use { target ->
                apk.inputStream().use { update.copyVerified(it, target, guard) }
                session.fsync(target)
            }
            // O Android anexa status e Intent de confirmação. O destino é explícito e privado.
            val intent = Intent(context, InstallResult::class.java)
            val flags = PendingIntent.FLAG_UPDATE_CURRENT or
                (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
            val result = PendingIntent.getBroadcast(context, id, intent, flags)
            check(prefs.edit().putInt(SESSION, id).putString(VERSION, update.app.version).commit())
            guard()
            session.commit(result.intentSender)
        }
    } catch (failure: Exception) {
        runCatching { installer.abandonSession(id) }
        prefs.edit().remove(SESSION).remove(VERSION).apply()
        throw failure
    }
}

class InstallResult : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val prefs = Updates.preferences(context)
        val session = prefs.getInt(SESSION, -1)
        if (session < 0 || session != intent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, -1)) return
        val version = prefs.getString(VERSION, "")
        val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)
        val result = when (status) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                val confirmation = intent.getParcelableExtra<Intent>(Intent.EXTRA_INTENT)
                if (confirmation != null) UpdateState(
                    "O Android pede confirmação para instalar a versão $version.",
                    confirmation = confirmation,
                ) else UpdateState("Abra as atualizações e tente instalar novamente.")
            }
            PackageInstaller.STATUS_SUCCESS -> UpdateState("Versão $version instalada.")
            PackageInstaller.STATUS_FAILURE_ABORTED -> UpdateState("Instalação cancelada. O aplicativo foi preservado.")
            PackageInstaller.STATUS_FAILURE_STORAGE -> UpdateState("Libere espaço no aparelho para atualizar.")
            PackageInstaller.STATUS_FAILURE_BLOCKED -> UpdateState("O Android bloqueou a instalação. Confira as permissões.")
            else -> UpdateState("A instalação não foi concluída. Verifique novamente pelo painel.")
        }
        if (result.confirmation == null) prefs.edit().remove(SESSION).remove(VERSION).apply()
        if (!Updates.signedIn(context)) return
        Updates.installationResult(result)
        if (status == PackageInstaller.STATUS_SUCCESS || status == PackageInstaller.STATUS_FAILURE_ABORTED) {
            UpdateNotification.clear(context)
        } else if (Updates.safe(context)) {
            UpdateNotification.show(context, result)
        }
    }
}

internal object UpdateNotification {
    private const val CHANNEL = "app_updates"
    private const val ID = 4203
    private fun manager(context: Context) = requireNotNull(context.getSystemService(NotificationManager::class.java))

    fun enabled(context: Context) = manager(context).areNotificationsEnabled() &&
        manager(context).getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE

    fun clear(context: Context) = manager(context).cancel(ID)

    fun show(context: Context, state: UpdateState) {
        if (Build.VERSION.SDK_INT >= 33 && context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
            != PackageManager.PERMISSION_GRANTED) return
        val manager = manager(context)
        manager.createNotificationChannel(NotificationChannel(
            CHANNEL, "Atualizações do aplicativo", NotificationManager.IMPORTANCE_LOW,
        ))
        if (!enabled(context)) return
        val open = PendingIntent.getActivity(context, 0, Intent(context, UpdateActivity::class.java)
            .putExtra("notice", true).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        manager.notify(ID, NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_radio)
            .setContentTitle(context.getString(R.string.panel_brand))
            .setContentText(state.message)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setLocalOnly(true).setOnlyAlertOnce(true).setAutoCancel(true)
            .setContentIntent(open).build())
    }
}
