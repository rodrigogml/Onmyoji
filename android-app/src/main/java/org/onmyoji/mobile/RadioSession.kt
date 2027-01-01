package org.onmyoji.mobile

import android.content.Context
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONObject
import java.io.IOException

internal data class RadioView(
    val status: String = "Preparando ligação…",
    val recording: Boolean = false,
    val paused: Boolean = false,
    val held: Boolean = false,
    val muted: Boolean = false,
    val playing: String? = null,
    val buffered: Boolean = false,
    val queued: Boolean = false,
    val older: Boolean = false,
    val durations: Map<String, Int> = emptyMap()
)

/** Estado de uma única ligação. Nunca autoriza autoplay com base apenas no histórico. */
internal class RadioSession(
    private val context: Context,
    private val api: RadioApi,
    private val draft: JSONObject,
    parent: CoroutineScope,
    private val view: MutableStateFlow<RadioView>,
    private val clips: MutableStateFlow<List<VoiceClip>>,
    private val finish: (String) -> Unit
) {
    private val scope = CoroutineScope(parent.coroutineContext + SupervisorJob(parent.coroutineContext[Job]))
    private val config = VoiceConfig.load(context)
    private var mic: VoiceCapture? = null
    private var cursor: Long? = null
    private var readingOlder = false
    private val historyLock = Mutex()
    private var closed = false
    private var sending = false
    private val outbox = ArrayDeque<VoiceTurn>()
    private val pending = mutableSetOf<String>()
    private val discarded = mutableSetOf<String>()
    private val autoplay = ArrayDeque<VoiceClip>()
    private var lastQueued: Pair<String, Double>? = null
    private var active = false
    private var interrupted = false
    private var resumeAfterHold = false
    private var listeningPaused = false
    private var thread = draft.string("conversation_id")
    private var ui: RadioView
        get() = view.value
        set(value) { if (!closed) view.value = value }

    private val player = RadioPlayer(api, scope, { clip, playing, duration ->
        mic?.setPlaying(playing)
        val measured = if (clip != null && duration > 0) ui.durations + (clip.attachment to duration) else ui.durations
        ui = ui.copy(playing = if (playing) clip?.attachment else null, durations = measured)
    }, { status("Falha ao reproduzir. Toque no áudio para tentar novamente.") })

    private fun status(message: String) { ui = ui.copy(status = message) }

    fun begin() {
        if (thread.isNotEmpty()) draft.safeId("conversation_id")
        mic = VoiceCapture(context, config, api.maxSeconds, ::speech)
        active = true
        if (!ui.held && !ui.muted) mic?.start()
        scope.launch {
            var last = android.os.SystemClock.elapsedRealtime()
            while (isActive) {
                delay(25000)
                try {
                    api.heartbeat()
                    last = android.os.SystemClock.elapsedRealtime()
                } catch (e: IOException) {
                    if (e is RadioError && e.status in listOf(401, 403, 409) ||
                        android.os.SystemClock.elapsedRealtime() - last >= 85000) {
                        finish("Sessão encerrada. Verifique o painel e reconecte.")
                        return@launch
                    }
                    status("Reconectando…")
                }
            }
        }
        scope.launch {
            while (isActive) {
                delay(5000)
                runCatching { NotificationChannels.poll(context, api) }
            }
        }
        scope.launch {
            while (isActive) {
                if (thread.isNotEmpty()) {
                    try {
                        refresh()
                    } catch (e: IOException) {
                        if (e is RadioError && e.status in listOf(401, 403, 404)) {
                            finish("Conversa indisponível. Verifique o acesso no celular.")
                            return@launch
                        }
                        status("Verifique a conexão.")
                    }
                }
                playNext()
                delay(if (pending.isEmpty()) 5000 else 1100)
            }
        }
    }

    fun hold(hold: Boolean = ui.held, muted: Boolean = ui.muted) {
        if (closed || (ui.held == hold && ui.muted == muted)) return
        val wasHeld = ui.held
        ui = ui.copy(held = hold, muted = muted)
        if (!active) return
        if (hold || muted) {
            mic?.pause()
            if (hold && !wasHeld && player.running) {
                resumeAfterHold = true
                player.pause()
            }
        } else {
            mic?.start()
            if (!listeningPaused) mic?.resume()
        }
        if (!hold && wasHeld && resumeAfterHold) {
            resumeAfterHold = false
            if (!ui.recording && !interrupted) player.resume()
        }
    }

    fun stop() {
        closed = true
        scope.cancel()
        mic?.stop()
        player.stop()
        outbox.clear()
        pending.clear()
        autoplay.clear()
    }

    private fun speech(event: SpeechEvent) {
        if (closed) return
        when (event) {
            SpeechEvent.Ready -> ui = ui.copy(status = "Pode falar", recording = false, paused = false)
            SpeechEvent.Started -> {
                if (player.running) interrupted = true
                player.pause()
                ui = ui.copy(status = "Gravando…", recording = true, paused = false)
            }
            SpeechEvent.Paused -> if (!ui.muted && !ui.held || ui.recording)
                ui = ui.copy(status = if (ui.recording) "Gravação pausada" else "Escuta pausada", paused = true)
            SpeechEvent.Cancelled, SpeechEvent.Recall -> {
                listeningPaused = false
                ui = ui.copy(status = "Fala descartada", recording = false, paused = false)
                if (event == SpeechEvent.Recall && !interrupted && !sending) {
                    if (ui.buffered) command("discard", null)
                    else if (lastQueued != null) command("queue", null)
                    else status("Nenhuma fala pendente para cancelar.")
                }
                if (interrupted && config.resumeOnCancel && !ui.held) player.resume()
                interrupted = false
                playNext()
            }
            is SpeechEvent.Audio -> {
                listeningPaused = false
                interrupted = false
                player.stop()
                autoplay.clear()
                ui = ui.copy(recording = false, paused = false)
                if (outbox.size >= 3) {
                    finish("Há três notas pendentes. Verifique a conexão.")
                    return
                }
                outbox.addLast(VoiceTurn(event.wav))
                drain()
            }
            is SpeechEvent.Failure -> finish(event.message)
        }
    }

    private fun drain() {
        if (sending || closed) return
        sending = true
        scope.launch {
            try {
                while (isActive && outbox.isNotEmpty()) {
                    val turn = outbox.first()
                    ui = ui.copy(status = "Enviando…", buffered = false)
                    val message = api.submit(draft, turn)
                    thread = draft.safeId("conversation_id")
                    val id = message.safeId()
                    outbox.removeFirst()
                    pending.add(id)
                    lastQueued = if (message.has("queue_revision")) id to message.getDouble("queue_revision") else null
                    ui = ui.copy(status = "Aguardando resposta", queued = lastQueued != null)
                    refresh()
                }
            } catch (e: IOException) {
                if (e is RadioError && e.status in listOf(401, 403)) {
                    finish("A sessão expirou.")
                } else if (outbox.isNotEmpty()) {
                    ui = ui.copy(status = "Envio pendente. Confira a conexão e tente novamente.", buffered = true)
                }
            } finally {
                sending = false
            }
        }
    }

    private suspend fun refresh(older: Boolean = false) = historyLock.withLock {
        val page = api.history(thread, if (older) cursor else null)
        val messages = page.objects("messages")
        if (older || cursor == null && clips.value.isEmpty()) {
            cursor = if (page.optBoolean("has_older")) page.getLong("previous_cursor") else null
            ui = ui.copy(older = cursor != null)
        }
        val audio = messages.flatMap { VoiceClip.from(thread, it) }.reversed()
        val merged = VoiceClip.merge(clips.value, audio, page, discarded)
        val visible = merged.mapTo(mutableSetOf()) { it.messageId }
        for (old in clips.value) if (old.mine && old.messageId !in visible) forget(old.messageId)
        clips.value = merged
        if (older) return@withLock
        for (m in messages) {
            val target = m.string("in_reply_to")
            if (m.string("role") == "assistant" && !m.optBoolean("intermediate") &&
                target in pending && m.string("state") == "completed") {
                val clip = audio.firstOrNull { it.responseTo == target }
                if (clip != null && pending.remove(target)) {
                    autoplay.addLast(clip)
                    status(if (clip.excerpt) "Trecho da resposta" else "Resposta recebida")
                } else if (m.string("voice_state") == "unavailable") {
                    pending.remove(target)
                    status("Narração indisponível. Confira a resposta no painel.")
                }
            }
            if (m.string("id") == lastQueued?.first && !m.has("queue_revision")) {
                lastQueued = null
                ui = ui.copy(queued = false)
            }
            if (m.string("state") in listOf("failed", "removed", "uncertain") && pending.remove(m.string("id"))) {
                status("Confira o pedido no painel.")
            }
        }
        playNext()
    }

    private fun playNext() {
        if (!closed && !ui.held && !ui.recording && !player.active && autoplay.isNotEmpty())
            player.play(autoplay.removeFirst())
    }

    private fun forget(message: String) {
        pending.remove(message)
        player.forget(message)
        if (lastQueued?.first == message) {
            lastQueued = null
            ui = ui.copy(queued = false)
        }
    }

    fun command(action: String, id: String?) {
        if (closed || !active || ui.held || (ui.muted && action !in listOf("play", "older"))) return
        when (action) {
            "pause" -> {
                listeningPaused = true
                mic?.pause()
            }
            "resume" -> {
                listeningPaused = false
                mic?.resume()
            }
            "cancel" -> if (ui.recording) mic?.cancel()
            "send" -> if (ui.recording) mic?.send()
            "retry" -> drain()
            "discard" -> if (!sending && ui.buffered) {
                outbox.removeFirstOrNull()
                ui = ui.copy(buffered = outbox.isNotEmpty(), status = "Cópia local descartada")
            }
            "queue" -> lastQueued?.let { (message, revision) ->
                lastQueued = null
                ui = ui.copy(queued = false)
                scope.launch {
                    try {
                        api.post("$CHATS/$thread/messages/$message/queue",
                            JSONObject().put("action", "discard").put("revision", revision))
                        discarded.add(message)
                        forget(message)
                        clips.value = clips.value.filterNot { it.messageId == message }
                        status("Fala removida da fila")
                    } catch (_: IOException) { status("Não foi possível remover a fala da fila.") }
                }
            }
            "play" -> if (!ui.recording) clips.value.firstOrNull { it.attachment == id }?.let { player.play(it) }
            "older" -> if (cursor != null && !readingOlder) scope.launch {
                readingOlder = true
                try { refresh(true) } catch (_: IOException) { status("Histórico indisponível.") }
                finally { readingOlder = false }
            }
        }
    }
}
