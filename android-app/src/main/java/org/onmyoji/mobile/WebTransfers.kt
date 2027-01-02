package org.onmyoji.mobile

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Process
import android.provider.OpenableColumns
import android.util.Base64
import android.webkit.CookieManager
import android.webkit.URLUtil
import android.webkit.ValueCallback
import android.webkit.WebChromeClient.FileChooserParams
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream

internal class WebTransfers(
    private val activity: MainActivity,
    private val scope: CoroutineScope,
    private val origin: String,
) {
    private val resolver get() = activity.contentResolver
    private var picker: ValueCallback<Array<Uri>>? = null
    private var share: Share? = null
    private var download: Download? = null

    private class Share(val text: String, val files: List<Uri>) {
        var index = 0
        var bytes = 0L
        var stream: InputStream? = null
        var reading = false
    }

    private class Download(val link: String?, val name: String) {
        var output: OutputStream? = null
        var busy = false
    }

    private fun readable(uri: Uri): Boolean =
        uri.scheme == "content" && !uri.authority.isNullOrEmpty() &&
            activity.checkUriPermission(uri, Process.myPid(), Process.myUid(),
                Intent.FLAG_GRANT_READ_URI_PERMISSION) == PackageManager.PERMISSION_GRANTED

    fun pick(callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
        if (picker != null) return false
        val types = params.acceptTypes.flatMap { it.split(',') }.filter { '/' in it }
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
            .setType(types.singleOrNull() ?: "*/*")
            .putExtra(Intent.EXTRA_ALLOW_MULTIPLE, params.mode == FileChooserParams.MODE_OPEN_MULTIPLE)
        if (types.size > 1) intent.putExtra(Intent.EXTRA_MIME_TYPES, types.toTypedArray())
        return try {
            activity.startActivityForResult(intent, PICK)
            picker = callback
            true
        } catch (_: android.content.ActivityNotFoundException) { false }
    }

    private fun uris(intent: Intent) = buildList<Uri> {
        intent.clipData?.let { clip ->
            for (i in 0 until clip.itemCount) clip.getItemAt(i).uri?.let(::add)
        }
        if (intent.action == Intent.ACTION_SEND_MULTIPLE) {
            intent.getParcelableArrayListExtra<Uri>(Intent.EXTRA_STREAM)?.let(::addAll)
        } else intent.getParcelableExtra<Uri>(Intent.EXTRA_STREAM)?.let(::add)
        if (isEmpty()) intent.data?.let(::add)
    }.distinct()

    fun receive(intent: Intent, ready: () -> Unit) {
        if (share != null) return activity.message("Conclua o compartilhamento anterior.")
        val incoming = runCatching {
            val files = uris(intent)
            val text = listOfNotNull(intent.getStringExtra(Intent.EXTRA_SUBJECT),
                intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString()).distinct().joinToString("\n").trim()
            require(files.size <= 10 && files.all(::readable) && text.length <= 16000)
            require(text.isNotEmpty() || files.isNotEmpty())
            Share(text, files)
        }.getOrNull() ?: return activity.message("Compartilhamento vazio, sem acesso ou acima do limite.")
        AlertDialog.Builder(activity).setTitle("Importar para ${activity.getString(R.string.panel_brand)}?")
            .setMessage("Abra o conteúdo compartilhado em $origin para escolher o rascunho. O envio será manual.")
            .setNegativeButton("Cancelar", null).setPositiveButton("Importar") { _, _ ->
                share = incoming
                ready()
            }.show()
    }

    fun pending() = share != null

    suspend fun readShare(): JSONObject {
        val source = checkNotNull(share)
        check(!source.reading)
        source.reading = true
        try {
            if (source.index == source.files.size) return JSONObject().put("text", source.text).put("done", true)
            return withContext(Dispatchers.IO) {
                val uri = source.files[source.index]
                val response = JSONObject()
                if (source.stream == null) {
                    val name = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)
                        ?.use { if (it.moveToFirst()) it.getString(0) else null }
                    response.put("name", safeName(name)).put("type", resolver.getType(uri) ?: "application/octet-stream")
                    source.stream = checkNotNull(resolver.openInputStream(uri))
                }
                val buffer = ByteArray(96 * 1024)
                val count = checkNotNull(source.stream).read(buffer)
                if (count < 0) {
                    source.stream?.close()
                    source.stream = null
                    source.index++
                    response.put("end", true)
                } else {
                    source.bytes += count
                    require(source.bytes <= 128L * 1024 * 1024)
                    response.put("data", Base64.encodeToString(buffer, 0, count, Base64.NO_WRAP))
                }
                response
            }
        } finally { source.reading = false }
    }

    fun discard() {
        val pending = share
        share = null
        runCatching { pending?.stream?.close() }
    }

    private fun safeName(value: String?) = File(value.orEmpty().replace('\\', '/')).name
        .filterNot(Char::isISOControl).take(150).takeUnless { it.isBlank() || it == "." || it == ".." } ?: "arquivo"

    fun download(url: String?, name: String?, mime: String?) {
        check(download == null)
        if (url != null) require(allowedDownload(url, origin))
        val target = Download(url, safeName(name))
        val intent = Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
            .setType(mime ?: "application/octet-stream").putExtra(Intent.EXTRA_TITLE, target.name)
        activity.startActivityForResult(intent, SAVE)
        download = target
    }

    fun attachment(url: String, disposition: String?, mime: String?) {
        runCatching {
            if (isInstaller(url, origin)) download(url, installerName(disposition, url == origin + INSTANCE_APK), APK_MIME)
            else if (url == origin + BUNDLE) download(url, bundleName(disposition), "application/octet-stream")
            else download(url, URLUtil.guessFileName(url, disposition, mime), mime)
        }
            .onFailure { activity.message("Não foi possível salvar o anexo.") }
    }

    fun result(request: Int, result: Int, intent: Intent?) {
        val data = intent?.takeIf { result == Activity.RESULT_OK }
        if (request == PICK) {
            val values = data?.let { runCatching { uris(it).filter(::readable).toTypedArray() }.getOrNull() }
            picker?.onReceiveValue(values)
            picker = null
        } else if (request == SAVE) {
            val file = download ?: return
            val target = data?.data?.takeIf { it.scheme == "content" }
            if (target == null) {
                download = null
                if (file.link == null) activity.emit("download", JSONObject().put("cancelled", true))
                return
            }
            val link = file.link
            if (link == null) {
                scope.launch {
                    try {
                        file.output = withContext(Dispatchers.IO) { checkNotNull(resolver.openOutputStream(target, "wt")) }
                        activity.emit("download")
                    } catch (_: Exception) {
                        failed()
                        activity.emit("download", JSONObject().put("failed", true))
                    }
                }
                return
            }
            val cookie = CookieManager.getInstance().getCookie(link).orEmpty()
            scope.launch {
                try {
                    withContext(Dispatchers.IO) {
                        val request = Request.Builder().url(link).header("Cookie", cookie).build()
                        client.newCall(request).execute().use { response ->
                            if (response.code != 200 || response.header("Content-Disposition")
                                    ?.startsWith("attachment", ignoreCase = true) != true) throw IOException()
                            if (isInstaller(link, origin)) {
                                val filename = installerName(response.header("Content-Disposition"), link == origin + INSTANCE_APK)
                                if (response.header("Content-Type")?.substringBefore(';')?.trim() != APK_MIME ||
                                    file.name != filename) throw IOException()
                            }
                            if (link == origin + BUNDLE &&
                                bundleName(response.header("Content-Disposition")) != file.name) throw IOException()
                            checkNotNull(resolver.openOutputStream(target, "wt")).use { out ->
                                checkNotNull(response.body).byteStream().copyTo(out)
                            }
                        }
                    }
                    activity.message("Anexo salvo.")
                } catch (_: Exception) { failed() }
                finally { download = null }
            }
        }
    }

    suspend fun writeBlob(chunk: String, last: Boolean) {
        val file = checkNotNull(download)
        check(file.link == null && !file.busy && chunk.length <= 140000)
        file.busy = true
        try {
            withContext(Dispatchers.IO) {
                val output = checkNotNull(file.output)
                output.write(Base64.decode(chunk, Base64.NO_WRAP))
                if (last) output.close()
            }
            if (last) {
                download = null
                activity.message("Arquivo salvo.")
            }
        } catch (e: Exception) {
            failed()
            throw e
        } finally { file.busy = false }
    }

    private fun failed() {
        runCatching { download?.output?.close() }
        download = null
        activity.message("Falha ao salvar. Verifique a conexão e o acesso ao arquivo.")
    }

    fun detach() {
        picker?.onReceiveValue(null)
        picker = null
        val target = download
        if (target != null && target.link == null) {
            runCatching { target.output?.close() }
            download = null
        }
    }

    companion object {
        private const val INSTALLER = "/api/applications/android"
        internal const val INSTANCE_APK = "/api/applications/instance/apk"
        private const val BUNDLE = "/?section=android&api=android&view=bundle"
        internal const val APK_MIME = "application/vnd.android.package-archive"
        private fun isInstaller(url: String, origin: String) =
            url == origin + INSTALLER || url == origin + INSTANCE_APK
        // A versão oferecida pelo painel pode ser mais recente que a instalada.
        private val installerHeader = Regex(
            """(?i:attachment;[ \t]*filename=)"([a-zA-Z0-9_-]+-(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}\.(?:apk|aab))"[ \t]*"""
        )
        internal fun bundleName(disposition: String?): String =
            installerHeader.matchEntire(disposition.orEmpty())?.groupValues?.get(1)
                ?.takeIf { it.length <= 150 && it.endsWith(".aab") }
                ?: throw IOException("Nome de pacote inválido.")
        internal fun installerName(disposition: String?, instance: Boolean = false): String =
            installerHeader.matchEntire(disposition.orEmpty())?.groupValues?.get(1)
                ?.takeIf { it.length <= 150 && it.endsWith(".apk") && (instance || it.substringBeforeLast('-') == "Onmyoji") }
                ?: throw IOException("Nome de instalador inválido.")
        internal fun allowedDownload(url: String, origin: String): Boolean =
            Panel.trusted(url, origin) && if (isInstaller(url, origin) || url == origin + BUNDLE) {
                BuildConfig.DIRECT_UPDATE || !Panel.fixed
            } else ATTACHMENT.matches(url.toHttpUrl().encodedPath)

        private const val PICK = 11
        private const val SAVE = 12
        private val ATTACHMENT = Regex("/api/conversations/[a-zA-Z0-9_-]{16,64}/attachments/[a-zA-Z0-9_-]{16,64}")
        private val client by lazy { OkHttpClient.Builder().followRedirects(false).followSslRedirects(false).build() }
    }
}
