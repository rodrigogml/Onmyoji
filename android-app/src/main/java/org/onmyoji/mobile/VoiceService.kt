package org.onmyoji.mobile

import android.Manifest
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.net.Uri
import android.telecom.DisconnectCause
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.app.Person
import androidx.core.app.ServiceCompat
import androidx.core.telecom.*
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONObject

class VoiceService : Service() {
    private val serviceJob = SupervisorJob()
    private val scope = CoroutineScope(serviceJob + Dispatchers.Main.immediate +
        CoroutineExceptionHandler { _, _ -> finish("A ligação foi interrompida.") })
    private var radio: RadioSession? = null
    private var api: RadioApi? = null
    private var control: CallControlScope? = null
    private var ending = false
    private var initiated = false

    override fun onBind(intent: Intent?) = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == END || intent == null) {
            finish()
        } else if (!initiated && !ending && intent.action == START) {
            initiated = true
            try {
                state.value = "connecting"
                view.value = RadioView()
                NotificationChannels.ensure(this)
                foreground()
                val draft = JSONObject(requireNotNull(intent.getStringExtra("draft")))
                val http = RadioApi(this)
                api = http
                val session = RadioSession(this, http, draft, scope, view, clips, ::finish)
                radio = session
                instance = this
                launchCall(session, http)
            } catch (_: Exception) {
                finish("Não foi possível iniciar a ligação. Confira o microfone no celular.")
            }
        }
        return START_NOT_STICKY
    }

    // O lint do AGP 8.13.1 não reconheceu os tipos no manifesto mesclado.
    // VoiceAndroidTest verifica os dois bits na declaração do serviço instalado.
    @android.annotation.SuppressLint("ForegroundServiceType")
    private fun foreground() {
        val end = PendingIntent.getService(this, 1, Intent(this, VoiceService::class.java)
            .setAction(END), PendingIntent.FLAG_IMMUTABLE)
        val open = PendingIntent.getActivity(this, 2, Intent(this, VoiceActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE)
        val person = Person.Builder().setName(getString(R.string.panel_brand)).setImportant(true).build()
        val notice = NotificationCompat.Builder(this, NotificationChannels.CALLS)
            .setStyle(NotificationCompat.CallStyle.forOngoingCall(person, end))
            .setSmallIcon(R.drawable.ic_radio).setContentIntent(open).setOngoing(true)
            .setSilent(true).setVisibility(NotificationCompat.VISIBILITY_PRIVATE).build()
        val types = if (android.os.Build.VERSION.SDK_INT >= 30)
            ServiceInfo.FOREGROUND_SERVICE_TYPE_PHONE_CALL or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
        else ServiceInfo.FOREGROUND_SERVICE_TYPE_PHONE_CALL
        ServiceCompat.startForeground(this, 743, notice, types)
    }

    private fun launchCall(session: RadioSession, http: RadioApi) {
        scope.launch {
            try {
                val telecom = CallsManager(this@VoiceService)
                telecom.registerAppWithTelecom(CallsManager.CAPABILITY_BASELINE)
                val attributes = CallAttributesCompat(getString(R.string.panel_brand), Uri.fromParts("sip", "radio@onmyoji.invalid", null),
                    CallAttributesCompat.DIRECTION_OUTGOING, CallAttributesCompat.CALL_TYPE_AUDIO_CALL,
                    CallAttributesCompat.SUPPORTS_SET_INACTIVE)
                telecom.addCall(attributes, {}, {
                    withContext(Dispatchers.Main.immediate) { control = null; finish() }
                }, {
                    withContext(Dispatchers.Main.immediate) { session.hold(hold = false) }
                }, {
                    withContext(Dispatchers.Main.immediate) { session.hold(hold = true) }
                }) {
                    val call = this
                    scope.launch {
                        if (ending) {
                            call.disconnect(DisconnectCause(DisconnectCause.LOCAL))
                            return@launch
                        }
                        control = call
                        try {
                            http.open()
                            if (ending) return@launch
                            check(call.setActive() is CallControlResult.Success)
                            if (ending) return@launch
                            foreground()
                            state.value = "active"
                            session.begin()
                        } catch (e: CancellationException) {
                            throw e
                        } catch (e: Exception) {
                            finish(when {
                                e is RadioError && e.status in listOf(401, 403) -> "Entre novamente no painel."
                                e is RadioError && e.reason == "voice_unavailable" -> "Habilite a transcrição, a síntese e o formato WAV no painel."
                                else -> "Não foi possível estabelecer a sessão de voz."
                            })
                        }
                    }
                    scope.launch { call.isMuted.collect { session.hold(muted = it) } }
                    scope.launch {
                        var bluetooth = false
                        call.currentCallEndpoint.collect {
                            val present = it.type == CallEndpointCompat.TYPE_BLUETOOTH
                            if (bluetooth && !present) finish("O áudio Bluetooth foi desconectado.")
                            bluetooth = present
                        }
                    }
                    scope.launch {
                        var projected = connected.value
                        connected.collect {
                            if (projected && !it) finish("Android Auto desconectado.")
                            projected = it
                        }
                    }
                }
                finish()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                finish("O Android não conseguiu estabelecer a ligação.")
            }
        }
    }

    private fun finish(message: String = "") {
        if (ending) return
        ending = true
        radio?.stop()
        api?.abort()
        instance = null
        clips.value = emptyList()
        state.value = "closing"
        view.value = RadioView(message.ifEmpty { "Ligação encerrada" })
        if (message.isNotEmpty()) Toast.makeText(this, message, Toast.LENGTH_LONG).show()
        val call = control
        control = null
        scope.launch {
            withTimeoutOrNull(3000) {
                launch { runCatching { call?.disconnect(DisconnectCause(DisconnectCause.LOCAL)) } }
                launch { runCatching { api?.close() } }
            }
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
        }
    }

    override fun onDestroy() {
        if (!ending) finish()
        serviceJob.cancel()
        state.value = ""
        super.onDestroy()
    }

    companion object {
        private const val START = "org.onmyoji.mobile.START"
        private const val END = "org.onmyoji.mobile.END"
        private var instance: VoiceService? = null
        val state = MutableStateFlow("")
        val connected = MutableStateFlow(false)
        internal val clips = MutableStateFlow<List<VoiceClip>>(emptyList())
        internal val view = MutableStateFlow(RadioView())

        fun start(context: Context, draft: JSONObject) {
            check(context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED)
            check(Panel.origin(context) != null)
            if (state.value.isNotEmpty()) return
            view.value = RadioView()
            state.value = "connecting"
            try {
                context.startForegroundService(Intent(context, VoiceService::class.java)
                    .setAction(START).putExtra("draft", draft.toString()))
            } catch (e: Exception) {
                state.value = ""
                throw e
            }
        }
        fun end(context: Context) {
            if (state.value == "closing") return
            instance?.finish() ?: run {
                context.stopService(Intent(context, VoiceService::class.java))
                state.value = ""
            }
        }
        internal fun command(action: String, id: String? = null) = instance?.radio?.command(action, id)
    }
}
