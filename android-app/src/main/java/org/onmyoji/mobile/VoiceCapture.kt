package org.onmyoji.mobile

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.os.Handler
import android.os.Looper
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONObject
import org.vosk.Model
import org.vosk.Recognizer
import java.io.File

/** Uma captura contínua por ligação. Áudio e reconhecimento ficam em memória no aparelho. */
class VoiceCapture(
    context: Context,
    private val config: VoiceConfig,
    private val maxSeconds: Int,
    private val onEvent: (SpeechEvent) -> Unit,
) {
    private val app = context.applicationContext
    private val main = Handler(Looper.getMainLooper())
    private enum class Control { PAUSE, RESUME, SEND, CANCEL }
    private var job: Job? = null
    private var controls: Channel<Control>? = null
    @Volatile private var playing = false

    fun setPlaying(playing: Boolean) { this.playing = playing }
    fun pause() { controls?.trySend(Control.PAUSE) }
    fun resume() { controls?.trySend(Control.RESUME) }
    fun send() { controls?.trySend(Control.SEND) }
    fun cancel() { controls?.trySend(Control.CANCEL) }

    fun start() {
        if (controls != null) return
        val commands = Channel<Control>(Channel.UNLIMITED)
        controls = commands
        // Ao sair da chamada, nem um evento já enfileirado pode iniciar um envio.
        fun post(event: SpeechEvent) {
            main.post {
                if (controls === commands) {
                    if (event is SpeechEvent.Failure) stop()
                    onEvent(event)
                }
            }
        }
        job = CoroutineScope(Dispatchers.IO).launch {
            var error = "Não foi possível carregar o reconhecimento de voz em português."
            try {
                val path = modelDirectory(app)
                ensureActive()
                Model(path).use { model ->
                    Recognizer(model, SPEECH_RATE.toFloat()).use { recognizer ->
                        recognizer.setWords(true)
                        val engine = SpeechEngine(config, maxSeconds, VoskDecoder(recognizer), ::post)
                        ensureActive()
                        error = "O microfone foi interrompido. Verifique o dispositivo e tente novamente."
                        record(commands, engine, ::post)
                    }
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: SecurityException) {
                post(SpeechEvent.Failure("Permita o acesso ao microfone no celular."))
            } catch (_: LinkageError) {
                post(SpeechEvent.Failure("Reconhecimento de voz indisponível neste aparelho."))
            } catch (_: Exception) {
                post(SpeechEvent.Failure(error))
            }
        }
    }

    fun stop() {
        val old = controls
        controls = null
        playing = false
        job?.cancel()
        old?.cancel()
        job = null
    }

    private suspend fun record(
        commands: Channel<Control>,
        engine: SpeechEngine,
        emit: (SpeechEvent) -> Unit,
    ) {
        if (app.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            throw SecurityException()
        }
        val minimum = AudioRecord.getMinBufferSize(
            SPEECH_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
        )
        check(minimum > 0)
        val mic = AudioRecord.Builder()
            .setAudioSource(MediaRecorder.AudioSource.VOICE_COMMUNICATION)
            .setAudioFormat(AudioFormat.Builder()
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                .setChannelMask(AudioFormat.CHANNEL_IN_MONO)
                .setSampleRate(SPEECH_RATE).build())
            .setBufferSizeInBytes(maxOf(minimum, SPEECH_RATE))
            .build()
        var echo: AcousticEchoCanceler? = null
        try {
            check(mic.state == AudioRecord.STATE_INITIALIZED)
            if (config.interruptPlayback && AcousticEchoCanceler.isAvailable()) {
                echo = runCatching { AcousticEchoCanceler.create(mic.audioSessionId) }.getOrNull()
            }
            val echoCancelled = echo?.let {
                runCatching { it.enabled = true; it.enabled }.getOrDefault(false)
            } ?: false
            fun startMic() {
                mic.startRecording()
                check(mic.recordingState == AudioRecord.RECORDSTATE_RECORDING)
            }
            startMic()
            emit(SpeechEvent.Ready)
            val samples = ShortArray(FRAME_SAMPLES)
            var offset = 0
            while (currentCoroutineContext().isActive) {
                if (engine.paused && mic.recordingState == AudioRecord.RECORDSTATE_RECORDING) {
                    mic.stop()
                    offset = 0
                }
                val command = if (engine.paused) commands.receive() else commands.tryReceive().getOrNull()
                if (command != null) {
                    when (command) {
                        Control.PAUSE -> engine.pause()
                        Control.RESUME -> engine.resume()
                        Control.SEND -> engine.send()
                        Control.CANCEL -> engine.cancel()
                    }
                    if (!engine.paused && mic.recordingState != AudioRecord.RECORDSTATE_RECORDING) startMic()
                    continue
                }
                val count = mic.read(samples, offset, samples.size - offset, AudioRecord.READ_NON_BLOCKING)
                check(count >= 0)
                if (count == 0) {
                    delay(5)
                    continue
                }
                offset += count
                if (offset == samples.size) {
                    engine.frame(samples, playing, echoCancelled)
                    offset = 0
                }
            }
        } finally {
            runCatching { echo?.release() }
            mic.release()
        }
    }
}

/** O reconhecedor nativo precisa de arquivos reais. A cópia nunca contém gravações. */
@Synchronized
private fun modelDirectory(context: Context): String {
    val name = "model-pt"
    val target = File(context.noBackupFilesDir, name)
    val installed = File(target, ".installed")
    val version = context.packageManager.getPackageInfo(context.packageName, 0).lastUpdateTime.toString()
    if (installed.isFile && installed.readText() == version && File(target, "final.mdl").isFile) {
        return target.absolutePath
    }
    fun copy(path: String, file: File) {
        val entries = checkNotNull(context.assets.list(path))
        if (entries.isEmpty()) {
            context.assets.open(path).use { source -> file.outputStream().use { source.copyTo(it) } }
        } else {
            check(file.isDirectory || file.mkdirs())
            for (entry in entries) copy("$path/$entry", File(file, entry))
        }
    }
    copy(name, target)
    check(File(target, "final.mdl").isFile)
    installed.writeText(version)
    return target.absolutePath
}

private class VoskDecoder(private val recognizer: Recognizer) : SpeechDecoder {
    private val words = mutableListOf<SpeechWord>()

    override fun feed(frame: ShortArray) {
        if (recognizer.acceptWaveForm(frame, frame.size)) append(recognizer.result)
    }

    private fun append(json: String) {
        val result = JSONObject(json).optJSONArray("result") ?: return
        for (index in 0 until result.length()) {
            val token = result.getJSONObject(index)
            words.add(SpeechWord(token.getString("word"), token.optDouble("conf", 0.0)))
        }
    }

    override fun finish(): List<SpeechWord> {
        append(recognizer.finalResult)
        return words.toList().also { words.clear() }
    }

    override fun reset() {
        words.clear()
        recognizer.reset()
    }
}
