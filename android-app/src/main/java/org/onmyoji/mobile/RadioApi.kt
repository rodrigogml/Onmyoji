package org.onmyoji.mobile

import android.content.Context
import android.webkit.CookieManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.util.UUID
import java.util.concurrent.TimeUnit

internal const val CHATS = "/api/conversations"
private const val SESSION = "$CHATS/voice-session"

internal class RadioError(val status: Int, val reason: String) : IOException(reason)
internal fun JSONObject.string(key: String) = if (isNull(key)) "" else optString(key)
internal fun JSONObject.objects(key: String): List<JSONObject> {
    val items = optJSONArray(key) ?: return emptyList()
    return List(items.length()) { items.getJSONObject(it) }
}
internal fun JSONObject.safeId(key: String = "id") =
    getString(key).also { require(it.matches(Regex("[a-zA-Z0-9_-]{16,64}"))) }

internal class RadioApi(context: Context) {
    private val app = context.applicationContext
    private val origin = requireNotNull(Panel.origin(app))
    private val client = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
        .retryOnConnectionFailure(false).callTimeout(40, TimeUnit.SECONDS).build()
    private var csrf = ""
    private var session = ""
    var maxSeconds = 0
        private set

    fun abort() = client.dispatcher.cancelAll()

    private suspend fun <T> request(path: String, body: RequestBody?, consume: (Response) -> T): T {
        require(path.startsWith("/api/") && Panel.origin(app) == origin)
        val cookie = CookieManager.getInstance().getCookie(origin + path)
            ?: throw RadioError(401, "login")
        val builder = Request.Builder().url(origin + path).header("Cookie", cookie)
            .header("Cache-Control", "no-store")
        if (body != null) {
            check(csrf.isNotBlank())
            builder.header("X-CSRF-Token", csrf).header("Origin", origin).post(body)
        }
        return withContext(Dispatchers.IO) {
            ensureActive()
            client.newCall(builder.build()).execute().use { response ->
                response.headers("Set-Cookie").forEach { CookieManager.getInstance().setCookie(origin + path, it) }
                if (!response.isSuccessful) {
                    val error = runCatching { JSONObject(response.peekBody(4096).string())
                        .optJSONObject("error")?.optString("code") }.getOrNull()
                    throw RadioError(response.code, error.orEmpty())
                }
                consume(response)
            }
        }
    }

    private suspend fun json(path: String, body: RequestBody? = null) =
        request(path, body) { JSONObject(requireNotNull(it.body).string()) }

    suspend fun get(path: String) = json(path)
    suspend fun post(path: String, fields: JSONObject): JSONObject {
        if (csrf.isEmpty()) csrf = get(SESSION).getString("csrf")
        return json(path, fields.toString().toRequestBody("application/json".toMediaType()))
    }

    suspend fun open() {
        val info = get(SESSION)
        csrf = info.getString("csrf")
        val limits = info.getJSONObject("limits")
        val bytes = minOf(limits.getLong("max_audio_bytes"), limits.getLong("max_batch_bytes"))
        val seconds = limits.getInt("max_audio_seconds")
        maxSeconds = minOf(if (seconds > 0) seconds else 300, ((bytes - 44) / 32000).coerceAtMost(300).toInt())
        val formats = info.getJSONArray("audio_formats")
        if (maxSeconds <= 0 || limits.getInt("max_files") < 1 ||
            !info.getBoolean("voice_replies") || !info.getBoolean("transcribe_voice") ||
            (0 until formats.length()).none { formats.getString(it) == "audio/wav" }) {
            throw RadioError(409, "voice_unavailable")
        }
        session = post(SESSION, JSONObject().put("action", "open")).safeId("voice_session")
    }

    suspend fun heartbeat() {
        post(SESSION, JSONObject().put("action", "heartbeat").put("voice_session", session))
    }

    suspend fun close() {
        if (session.isNotEmpty()) post(SESSION, JSONObject().put("action", "close").put("voice_session", session))
        session = ""
    }

    suspend fun submit(draft: JSONObject, turn: VoiceTurn): JSONObject {
        check(session.isNotBlank())
        if (draft.string("conversation_id").isEmpty()) {
            val created = post(CHATS, turn.creation(draft)).getJSONObject("conversation")
            draft.put("conversation_id", created.safeId())
        }
        val root = "$CHATS/" + draft.safeId("conversation_id")
        if (turn.attachment == null) {
            val path = "$root/attachments?name=voz.wav&upload_id=" + turn.uploadId
            turn.attachment = json(path, turn.wav.toRequestBody("application/octet-stream".toMediaType()))
                .getJSONObject("attachment").safeId()
        }
        val result = post("$root/messages", turn.message(draft, session)).getJSONObject("message")
        draft.remove("planning")
        draft.remove("skill_ids")
        draft.remove("specialist_prompt")
        return result
    }

    suspend fun history(thread: String, before: Long? = null) =
        get("$CHATS/$thread/messages?limit=20" + (before?.let { "&before=$it" } ?: ""))

    suspend fun audio(clip: VoiceClip): File {
        val file = File.createTempFile("radio-", ".audio", app.cacheDir)
        try {
            request("$CHATS/${clip.thread}/attachments/${clip.attachment}?view=audio", null) { response ->
                val body = requireNotNull(response.body)
                require(response.code == 200 && body.contentType()?.type == "audio")
                file.outputStream().use { body.byteStream().copyTo(it) }
            }
            return file
        } catch (e: Throwable) {
            file.delete()
            throw e
        }
    }
}

internal class VoiceTurn(val wav: ByteArray) {
    private val createId = UUID.randomUUID().toString()
    val uploadId = UUID.randomUUID().toString()
    private val messageId = UUID.randomUUID().toString()
    var attachment: String? = null

    fun creation(draft: JSONObject) = JSONObject().put("client_creation_id", createId).apply {
        for (field in listOf("project_id", "model", "reasoning_effort", "service_tier", "learning_mode"))
            draft.string(field).takeIf { it.isNotBlank() }?.let { put(field, it) }
    }

    fun message(draft: JSONObject, session: String): JSONObject {
        val ids = JSONArray().put(requireNotNull(attachment))
        return JSONObject().put("client_message_id", messageId).put("text", "")
            .put("reply_mode", "radio").put("voice_session", session)
            .put("attachment_ids", ids).put("voice_note_ids", ids).apply {
                for (key in listOf("specialist_id", "specialist_project_id", "work_id", "continue_from_message_id"))
                    draft.string(key).takeIf { it.isNotBlank() }?.let { put(key, it) }
                if (draft.optBoolean("specialist_prompt")) put("specialist_prompt", true)
                draft.optJSONArray("skill_ids")?.takeIf { it.length() > 0 }?.let { put("skill_ids", it) }
                if (draft.optBoolean("planning")) put("planning", true)
            }
    }
}

internal data class VoiceClip(val thread: String, val attachment: String, val mine: Boolean,
                             val time: Long, val excerpt: Boolean, val responseTo: String?,
                             val messageId: String, val sequence: Long) {
    companion object {
        fun from(thread: String, message: JSONObject): List<VoiceClip> {
            val mine = message.string("role") == "user"
            if (!mine && (message.string("role") != "assistant" || message.optBoolean("intermediate"))) return emptyList()
            val notes = message.optJSONArray("voice_note_ids") ?: JSONArray()
            return message.objects("attachments").mapNotNull { item ->
                if (!item.string("media_type").startsWith("audio/")) return@mapNotNull null
                val id = item.safeId()
                if (mine && (0 until notes.length()).none { notes.getString(it) == id }) return@mapNotNull null
                val narrated = !mine && message.string("voice_state") == "ready" &&
                    message.string("narration_attachment_id") == id
                val auto = narrated && message.string("state") == "completed" && message.string("reply_mode") == "radio"
                VoiceClip(thread, id, mine, (message.optDouble("created_at", 0.0) * 1000).toLong(),
                    narrated && message.optBoolean("narration_excerpt"),
                    if (auto) message.string("in_reply_to") else null,
                    message.string("id"), message.optLong("sequence"))
            }
        }

        // Uma janela substitui só a faixa que o servidor devolveu. Notas
        // descartadas em outro cliente deixam de fazer parte dessa faixa.
        fun merge(previous: List<VoiceClip>, fresh: List<VoiceClip>, page: JSONObject,
                  discarded: Set<String>): List<VoiceClip> {
            val first = if (page.optBoolean("has_older")) page.getLong("previous_cursor") else 0L
            val last = if (page.optBoolean("has_newer")) page.getLong("next_cursor") else Long.MAX_VALUE
            return (fresh + previous.filter { it.sequence !in first..last })
                .filterNot { it.messageId in discarded }
                .distinctBy { it.attachment }.sortedByDescending { it.sequence }
        }
    }
}
