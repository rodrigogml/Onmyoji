package org.onmyoji.mobile

import android.content.Context
import org.json.JSONObject
import java.text.Normalizer
import java.util.Locale

/** Preferências deste aparelho. Uma sessão usa a mesma cópia até a chamada terminar. */
data class VoiceConfig(
    val endWord: String = "Câmbio",
    val cancelPhrase: String = "Cancela a fala",
    val cancelSeconds: Int = 2,
    val silenceSend: Boolean = false,
    val silenceSeconds: Int = 3,
    val interruptPlayback: Boolean = true,
    val resumeOnCancel: Boolean = true,
    val sensitivity: Int = 50,
) {
    init {
        require(listOf(endWord, cancelPhrase).all { it.length in 1..40 && command.matches(it) }) {
            "Use letras, espaços e hífens nos comandos, com até 40 caracteres."
        }
        require(normalizeCommand(endWord) != normalizeCommand(cancelPhrase)) {
            "Os comandos de envio e cancelamento precisam ser diferentes."
        }
        require(cancelSeconds in 1..10 && silenceSeconds in 1..30 && sensitivity in 0..100) {
            "Confira os tempos de silêncio e a sensibilidade."
        }
    }

    fun toJson(): JSONObject = JSONObject()
        .put("end_word", endWord)
        .put("cancel_phrase", cancelPhrase)
        .put("cancel_seconds", cancelSeconds)
        .put("silence_send", silenceSend)
        .put("silence_seconds", silenceSeconds)
        .put("interrupt_playback", interruptPlayback)
        .put("resume_on_cancel", resumeOnCancel)
        .put("sensitivity", sensitivity)

    companion object {
        private val command = Regex("""\p{L}+(?:[ -]\p{L}+)*""")
        private const val KEY = "voice_config"
        private fun preferences(context: Context) =
            context.getSharedPreferences("onmyoji_voice", Context.MODE_PRIVATE)

        fun load(context: Context): VoiceConfig {
            val raw = preferences(context).getString(KEY, null) ?: return VoiceConfig()
            return runCatching { fromJson(JSONObject(raw)) }.getOrElse { VoiceConfig() }
        }

        fun save(context: Context, data: JSONObject): VoiceConfig {
            val config = fromJson(data, load(context))
            preferences(context).edit().putString(KEY, config.toJson().toString()).apply()
            return config
        }

        internal fun fromJson(data: JSONObject, base: VoiceConfig = VoiceConfig()): VoiceConfig {
            fun invalid(): Nothing = throw IllegalArgumentException("Valor inválido nas opções de voz.")
            fun phrase(name: String, default: String): String {
                if (!data.has(name)) return default
                val text = data.opt(name) as? String ?: invalid()
                return Normalizer.normalize(text.trim(), Normalizer.Form.NFC)
            }
            fun number(name: String, default: Int): Int {
                if (!data.has(name)) return default
                val value = data.opt(name) as? Number ?: invalid()
                if (value.toDouble() != value.toInt().toDouble()) invalid()
                return value.toInt()
            }
            fun flag(name: String, default: Boolean): Boolean =
                if (data.has(name)) data.opt(name) as? Boolean ?: invalid() else default

            return VoiceConfig(
                endWord = phrase("end_word", base.endWord),
                cancelPhrase = phrase("cancel_phrase", base.cancelPhrase),
                cancelSeconds = number("cancel_seconds", base.cancelSeconds),
                silenceSend = flag("silence_send", base.silenceSend),
                silenceSeconds = number("silence_seconds", base.silenceSeconds),
                interruptPlayback = flag("interrupt_playback", base.interruptPlayback),
                resumeOnCancel = flag("resume_on_cancel", base.resumeOnCancel),
                sensitivity = number("sensitivity", base.sensitivity),
            )
        }
    }
}

private val accents = Regex("""\p{M}+""")

internal fun normalizeCommand(command: String): String =
    Normalizer.normalize(command, Normalizer.Form.NFD)
        .replace(accents, "").lowercase(Locale.ROOT).replace('-', ' ')
