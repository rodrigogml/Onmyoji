package org.onmyoji.mobile

import android.media.AudioAttributes
import android.media.MediaPlayer
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

/** O player fica preparado na pausa para preservar inclusive a posição de uma fala longa. */
internal class RadioPlayer(
    private val api: RadioApi,
    private val scope: CoroutineScope,
    private val update: (VoiceClip?, Boolean, Int) -> Unit,
    private val failed: () -> Unit
) {
    private var loading: Job? = null
    private var player: MediaPlayer? = null
    private var clip: VoiceClip? = null
    private var waiting = false
    private var prepared = false
    val active get() = clip != null
    val running get() = active && !waiting

    fun play(item: VoiceClip) {
        if (item == clip) {
            if (waiting) resume() else pause()
            return
        }
        stop()
        clip = item
        loading = scope.launch {
            try {
                val file = api.audio(item)
                try {
                    val media = MediaPlayer()
                    player = media
                    media.setAudioAttributes(AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                    file.inputStream().use { media.setDataSource(it.fd) }
                    media.setOnPreparedListener {
                        if (player === it) {
                            prepared = true
                            if (!waiting) resume() else update(clip, false, it.duration)
                        }
                    }
                    media.setOnCompletionListener { if (player === it) stop() }
                    media.setOnErrorListener { source, _, _ ->
                        if (player === source) { stop(); failed() }
                        true
                    }
                    media.prepareAsync()
                } finally { file.delete() }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                stop()
                failed()
            }
        }
    }

    fun pause() {
        waiting = true
        val media = player
        if (prepared && media != null) {
            media.pause()
            update(clip, false, media.duration)
        }
    }

    fun resume() {
        waiting = false
        val media = player
        if (prepared && media != null) {
            update(clip, true, media.duration)
            media.start()
        }
    }

    fun forget(message: String) {
        if (clip?.messageId == message) stop()
    }

    fun stop() {
        loading?.cancel()
        loading = null
        player?.release()
        player = null
        clip = null
        prepared = false
        waiting = false
        update(null, false, 0)
    }
}
