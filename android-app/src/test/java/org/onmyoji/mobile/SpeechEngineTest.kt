package org.onmyoji.mobile

import org.json.JSONObject
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.nio.ByteBuffer
import java.nio.ByteOrder

class SpeechEngineTest {
    private class Fixture(config: VoiceConfig = VoiceConfig(), maxSeconds: Int = 20) : SpeechDecoder {
        private val quiet = ShortArray(FRAME_SAMPLES)
        private val tone = ShortArray(FRAME_SAMPLES) { if (it % 80 < 40) 2000 else -2000 }
        private val command = ShortArray(FRAME_SAMPLES) { if (it % 80 < 40) 3000 else -3000 }
        val events = mutableListOf<SpeechEvent>()
        val engine = SpeechEngine(config, maxSeconds, this, events::add)
        var decodedFrames = 0
        private var words = emptyList<SpeechWord>()

        override fun feed(frame: ShortArray) { decodedFrames++ }
        override fun finish() = words.also { reset() }
        override fun reset() { words = emptyList() }

        fun voice(
            text: String, millis: Int = 400, confidence: Double = 0.93,
            playing: Boolean = false, echo: Boolean = true, isCommand: Boolean = false,
        ) {
            words = text.split(" ").filter { it.isNotEmpty() }.map { SpeechWord(it, confidence) }
            repeat(millis / FRAME_MS) { engine.frame(if (isCommand) command else tone, playing, echo) }
        }

        fun silence(millis: Int) {
            repeat(millis / FRAME_MS) { engine.frame(quiet, false, false) }
        }

        fun audio() = events.filterIsInstance<SpeechEvent.Audio>().single().wav
    }

    @Test fun configRoundTripAndValidation() {
        val base = VoiceConfig()
        assertEquals("Câmbio", base.endWord)
        assertEquals("Cancela a fala", base.cancelPhrase)
        assertEquals(2, base.cancelSeconds)
        assertFalse(base.silenceSend)
        assertEquals(base, VoiceConfig.fromJson(base.toJson()))
        val custom = VoiceConfig("Agora", "Voltar atrás", 5, true, 2, false, false, 95)
        assertEquals(custom, VoiceConfig.fromJson(custom.toJson()))
        assertEquals(custom.copy(sensitivity = 0), VoiceConfig.fromJson(JSONObject().put("sensitivity", 0), custom))
        for ((key, value) in mapOf(
            "end_word" to "#", "cancel_phrase" to "cambio", "cancel_seconds" to 11,
            "silence_seconds" to -2, "sensitivity" to 101, "silence_send" to "true",
        )) {
            assertThrows(IllegalArgumentException::class.java) {
                VoiceConfig.fromJson(JSONObject().put(key, value))
            }
        }
    }

    @Test fun noRecordingOfAmbientSilenceOrShortImpulses() = with(Fixture()) {
        silence(120_000)
        voice("", 60)
        silence(5000)
        engine.send()
        assertEquals(0, decodedFrames)
        assertTrue(events.isEmpty())
    }

    @Test fun unattendedPlaybackDoesNotTriggerEchoOrBreakIntoSpeechWithoutCancellation() {
        for ((config, echo) in listOf(VoiceConfig() to false, VoiceConfig(interruptPlayback = false) to true)) {
            with(Fixture(config)) {
                voice("uma resposta", playing = true, echo = echo)
                silence(500)
                voice("câmbio", playing = true, echo = echo)
                silence(800)
                assertTrue(events.isEmpty())
                assertEquals(0, decodedFrames)
            }
        }
    }

    @Test fun sustainedVoiceInterruptsInLessThan300msWithEchoCancellation() = with(Fixture()) {
        voice("olá", 160, playing = true)
        assertTrue(events.isEmpty())
        voice("olá", 40, playing = true)
        assertEquals(listOf(SpeechEvent.Started), events)
        engine.cancel()
        assertEquals(SpeechEvent.Cancelled, events.last())
    }

    @Test fun onlyIsolatedCommandSendsOnceAndCommandSamplesAreExcluded() = with(Fixture()) {
        voice("qual é o câmbio do dólar")
        silence(12_000)
        voice("consulte o câmbio")
        silence(1200)
        assertEquals(listOf(SpeechEvent.Started), events)
        voice("CAMBIO", isCommand = true)
        silence(680)
        assertEquals(1, events.size)
        silence(10_000)
        val audio = audio()
        val wav = ByteBuffer.wrap(audio).order(ByteOrder.LITTLE_ENDIAN)
        assertEquals("RIFF", String(audio, 0, 4))
        assertEquals("WAVE", String(audio, 8, 4))
        assertEquals(SPEECH_RATE, wav.getInt(24))
        assertEquals(1, wav.getShort(22).toInt())
        assertEquals(16, wav.getShort(34).toInt())
        assertEquals(audio.size - 44, wav.getInt(40))
        assertTrue(audio.size < 2 * SPEECH_RATE * 2)
        val pcm = ShortArray((audio.size - 44) / 2)
        wav.position(44)
        wav.asShortBuffer().get(pcm)
        assertTrue(2000 in pcm)
        assertFalse(3000 in pcm)
        assertEquals(2, events.size)
    }

    @Test fun loneCommandAndLowConfidenceNeverSend() = with(Fixture()) {
        voice("câmbio")
        silence(800)
        assertEquals(SpeechEvent.Cancelled, events.last())
        voice("câmbio", confidence = 0.3)
        silence(5000)
        assertEquals(SpeechEvent.Started, events.last())
        assertTrue(events.none { it is SpeechEvent.Audio })
    }

    @Test fun cancellationOverridesShorterSilenceSendAndWaitsTwoSeconds() =
        with(Fixture(VoiceConfig(silenceSend = true, silenceSeconds = 1))) {
            voice("pergunta")
            silence(440)
            voice("agora cancela a fala")
            silence(1980)
            assertEquals(listOf(SpeechEvent.Started), events)
            silence(20)
            assertEquals(SpeechEvent.Cancelled, events.last())
            voice("novo turno")
            silence(1000)
            assertEquals(4, events.size)
            assertTrue(events.last() is SpeechEvent.Audio)
        }

    @Test fun moreSpeechBeforeTimeoutRevokesBothCommands() = with(Fixture()) {
        voice("exemplo")
        silence(420)
        voice("cancela a fala")
        silence(1980)
        voice("em outro contexto")
        silence(3000)
        voice("câmbio")
        silence(680)
        voice("do dólar")
        silence(5000)
        assertEquals(listOf(SpeechEvent.Started), events)
        engine.send()
        assertTrue(events.last() is SpeechEvent.Audio)
    }

    @Test fun portugueseElisionIsLimitedToTheDefaultCancelPhrase() {
        with(Fixture()) {
            voice("cancela fala", confidence = 0.68)
            silence(2000)
            assertEquals(SpeechEvent.Recall, events.last())
        }
        with(Fixture(VoiceConfig(cancelPhrase = "Desistir"))) {
            voice("cancela fala")
            silence(3000)
            assertEquals(listOf(SpeechEvent.Started), events)
        }
    }

    @Test fun explicitSendDuringCommandDelayStillRemovesTheCommand() {
        val manual = Fixture().apply {
            voice("pergunta")
            silence(500)
            engine.send()
        }
        val commanded = Fixture().apply {
            voice("pergunta")
            silence(500)
            voice("câmbio", isCommand = true)
            silence(400)
            engine.send()
            silence(3000)
        }
        assertArrayEquals(manual.audio(), commanded.audio())
    }

    @Test fun noAutomaticSendForUnrecognizedNoise() =
        with(Fixture(VoiceConfig(silenceSend = true))) {
            voice("")
            silence(12_000)
            assertTrue(events.none { it is SpeechEvent.Audio })
        }

    @Test fun pausePreservesClipAndExcludesPausedSamples() {
        val one = Fixture().apply {
            voice("oi")
            engine.send()
        }
        val two = Fixture().apply {
            voice("oi", 200)
            engine.pause()
            voice("ignorar", 1500, isCommand = true)
            silence(30_000)
            engine.resume()
            voice("oi", 200)
            engine.pause()
            engine.send()
            engine.send()
        }
        assertArrayEquals(one.audio(), two.audio())
        assertEquals(2, two.events.count { it == SpeechEvent.Paused })
        assertFalse(two.engine.paused)
    }

    @Test fun hardLimitPausesWithoutSendingAndCancelStartsFresh() = with(Fixture(maxSeconds = 1)) {
        voice("fala", 2300)
        assertTrue(engine.paused)
        engine.resume()
        assertTrue(engine.paused)
        assertEquals(listOf(SpeechEvent.Started, SpeechEvent.Paused), events)
        engine.send()
        assertEquals(44 + 2 * SPEECH_RATE, audio().size)
        voice("outra fala")
        engine.cancel()
        silence(2000)
        engine.send()
        assertEquals(SpeechEvent.Cancelled, events.last())
    }

    @Test fun customCommandsAndSilenceSettingAreHonored() =
        with(Fixture(VoiceConfig("Pode enviar", "Desistir", 1, true, 5))) {
            voice("olá")
            silence(600)
            voice("câmbio")
            silence(1200)
            assertEquals(1, events.size)
            voice("pode enviar")
            silence(800)
            assertTrue(events.last() is SpeechEvent.Audio)
            voice("desistir")
            silence(1000)
            assertEquals(SpeechEvent.Recall, events.last())
            voice("outra nota")
            silence(4980)
            assertEquals(SpeechEvent.Started, events.last())
            silence(20)
            assertTrue(events.last() is SpeechEvent.Audio)
        }
}
