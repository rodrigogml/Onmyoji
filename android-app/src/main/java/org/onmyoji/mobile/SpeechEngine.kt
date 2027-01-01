package org.onmyoji.mobile

import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.ArrayDeque
import kotlin.math.sqrt

sealed class SpeechEvent {
    object Ready : SpeechEvent()
    object Started : SpeechEvent()
    object Paused : SpeechEvent()
    object Cancelled : SpeechEvent()
    object Recall : SpeechEvent()
    data class Audio(val wav: ByteArray) : SpeechEvent()
    data class Failure(val message: String) : SpeechEvent()
}

internal const val SPEECH_RATE = 16_000
internal const val FRAME_MS = 20
internal const val FRAME_SAMPLES = SPEECH_RATE * FRAME_MS / 1000

internal data class SpeechWord(val text: String, val confidence: Double)

/** Só hipóteses finais, nunca o resultado parcial de uma palavra em andamento. */
internal interface SpeechDecoder {
    fun feed(frame: ShortArray)
    fun finish(): List<SpeechWord>
    fun reset()
}

/** O relógio conta amostras. Pausar a captura também congela os tempos dos comandos. */
internal class SpeechEngine(
    private val config: VoiceConfig,
    maxSeconds: Int,
    private val decoder: SpeechDecoder,
    private val notify: (SpeechEvent) -> Unit,
) {
    private val end = normalizeCommand(config.endWord).split(' ')
    private val cancel = normalizeCommand(config.cancelPhrase).split(' ')
    // Na fala encadeada "cancela a" pode sair como um único "cancela" no modelo pt.
    private val elidedCancel = listOf("cancela", "fala").takeIf {
        cancel == listOf("cancela", "a", "fala") && end != it
    }
    private val limit = (if (maxSeconds > 0) maxSeconds else 300).coerceAtMost(300) * 1000 / FRAME_MS
    private val detector = SpeechDetector(config.sensitivity)
    private val frames = ArrayList<ShortArray>()
    private val lead = ArrayDeque<ShortArray>()
    private var onsetMs = 0
    private var quietMs = 0
    private var segmentStart = 0
    private var speaking = false
    private var heardWords = false
    private var pending = Command.NONE
    private enum class Command { NONE, SEND, CANCEL, RECALL }

    var paused: Boolean = false
        private set

    fun frame(samples: ShortArray, playing: Boolean, echoCancelled: Boolean) {
        if (paused) return
        if (playing && (!config.interruptPlayback || !echoCancelled)) {
            lead.clear()
            onsetMs = 0
            return
        }
        val voice = detector.voiced(samples, playing)
        if (speaking) {
            quietMs = if (voice) 0 else quietMs + FRAME_MS
            decoder.feed(samples)
            // Guarda apenas uma cauda curta. O restante do silêncio só alimenta o reconhecedor.
            if (quietMs <= 100) frames.add(samples.copyOf())
            if (quietMs >= 300) finishSegment()
        } else {
            // Pré-rolagem circular para preservar o começo da fala sem gravar o ambiente.
            if (lead.size == 240 / FRAME_MS) lead.removeFirst()
            lead.addLast(samples.copyOf())
            onsetMs = if (voice) onsetMs + FRAME_MS else 0
            if (onsetMs >= (if (playing) 180 else 100)) {
                if (frames.isEmpty()) notify(SpeechEvent.Started)
                segmentStart = frames.size
                pending = Command.NONE
                speaking = true
                for (part in lead) {
                    if (frames.size >= limit) break
                    frames.add(part)
                    decoder.feed(part)
                }
                lead.clear()
                onsetMs = 0
                quietMs = 0
            } else if (!voice && frames.isNotEmpty()) {
                quietMs += FRAME_MS
                checkSilence()
            }
        }
        if (frames.size >= limit) pause()
    }

    private fun finishSegment() {
        speaking = false
        val words = decoder.finish()
        fun matches(command: List<String>): Boolean =
            words.size >= command.size && words.takeLast(command.size).zip(command).all { (word, token) ->
                word.confidence >= 0.60 && normalizeCommand(word.text) == token
            }

        pending = when {
            segmentStart == 0 && (words.size == cancel.size && matches(cancel) ||
                elidedCancel != null && words.size == elidedCancel.size && matches(elidedCancel)) -> Command.RECALL
            matches(cancel) || (elidedCancel != null && matches(elidedCancel)) -> Command.CANCEL
            // "Qual é o câmbio do dólar?" e "consulte o câmbio" continuam sendo conteúdo.
            words.size == end.size && matches(end) -> Command.SEND
            else -> Command.NONE
        }
        if (pending == Command.NONE && words.any { it.confidence >= 0.5 && it.text != "[unk]" }) {
            heardWords = true
        }
    }

    private fun checkSilence() {
        when (pending) {
            Command.RECALL -> if (quietMs >= config.cancelSeconds * 1000) {
                clear()
                notify(SpeechEvent.Recall)
            }
            Command.CANCEL -> if (quietMs >= config.cancelSeconds * 1000) cancel()
            Command.SEND -> if (quietMs >= 700) {
                if (heardWords || segmentStart == 0) send() else {
                    trimCommand()
                    pause()
                }
            }
            Command.NONE -> if (config.silenceSend && heardWords &&
                quietMs >= config.silenceSeconds * 1000) send()
        }
    }

    fun pause() {
        if (paused) return
        paused = true
        lead.clear()
        onsetMs = 0
        notify(SpeechEvent.Paused)
    }

    fun resume() {
        if (!paused || frames.size >= limit) return
        paused = false
        notify(if (frames.isEmpty()) SpeechEvent.Ready else SpeechEvent.Started)
    }

    fun send() {
        if (pending == Command.SEND) {
            trimCommand()
            if (frames.isEmpty()) return cancel()
        }
        if (frames.isEmpty()) return
        val wav = encodeWav(frames)
        clear()
        notify(SpeechEvent.Audio(wav))
    }

    private fun trimCommand() {
        // Descartar a expressão inteira, inclusive a pré-rolagem da palavra de envio.
        frames.subList(segmentStart, frames.size).clear()
        pending = Command.NONE
    }

    fun cancel() {
        clear()
        notify(SpeechEvent.Cancelled)
    }

    private fun clear() {
        lead.clear()
        frames.clear()
        decoder.reset()
        onsetMs = 0
        quietMs = 0
        segmentStart = 0
        speaking = false
        heardWords = false
        pending = Command.NONE
        paused = false
    }
}

private class SpeechDetector(sensitivity: Int) {
    private val minimum = 620.0 - 5 * sensitivity
    private var background = 100.0

    fun voiced(samples: ShortArray, playing: Boolean): Boolean {
        var energy = 0.0
        var crossings = 0
        var previous = samples[0]
        for (sample in samples) {
            energy += sample.toDouble() * sample
            if ((previous < 0) != (sample < 0)) crossings++
            previous = sample
        }
        val level = sqrt(energy / samples.size)
        val threshold = maxOf(minimum, background * 2.4) * (if (playing) 1.8 else 1.0)
        val voice = level > threshold && crossings in 2..(samples.size / 3)
        if (!voice && !playing) background += (minOf(level, threshold) - background) * 0.04
        return voice
    }
}

/** PCM mono 16 bits little endian, diretamente aceito pelo canal Web. */
private fun encodeWav(frames: List<ShortArray>): ByteArray {
    val size = frames.size * FRAME_SAMPLES * 2
    val wav = ByteBuffer.allocate(44 + size).order(ByteOrder.LITTLE_ENDIAN)
    wav.put("RIFF".toByteArray()).putInt(size + 36)
    wav.put("WAVEfmt ".toByteArray()).putInt(16).putShort(1).putShort(1)
    wav.putInt(SPEECH_RATE).putInt(SPEECH_RATE * 2).putShort(2).putShort(16)
    wav.put("data".toByteArray()).putInt(size)
    val pcm = wav.asShortBuffer()
    frames.forEach { pcm.put(it) }
    return wav.array()
}
