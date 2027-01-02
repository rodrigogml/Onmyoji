package org.onmyoji.mobile

import android.content.Context
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.net.Network
import android.webkit.CookieManager
import okhttp3.Dns
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

internal class LoginRequired : IOException()
internal class UpdateUnavailable : IOException()
internal class UpdateDeferred : IOException()

private fun PackageInfo.identity(): AppIdentity {
    // Só o certificado atual do APK instalado é âncora de confiança.
    val signer = requireNotNull(signingInfo?.apkContentsSigners?.singleOrNull())
    return AppIdentity(packageName, longVersionCode, requireNotNull(versionName),
        MessageDigest.getInstance("SHA-256").digest(signer.toByteArray()).hex())
}

/** Mantém a transferência na mesma rede. A perda do Wi-Fi nunca migra o APK para dados móveis. */
internal class UpdateSource(
    private val context: Context,
    network: Network,
    private val allowed: () -> Unit,
) {
    private val origin = requireNotNull(Panel.canonical(BuildConfig.PANEL_ORIGIN))
    private val manager = context.packageManager
    private val installed = manager.getPackageInfo(context.packageName, PackageManager.GET_SIGNING_CERTIFICATES)
        .identity()
    private val client = OkHttpClient.Builder()
        .followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false)
        .socketFactory(network.socketFactory)
        .dns(object : Dns {
            override fun lookup(hostname: String) = network.getAllByName(hostname).toList()
        })
        .readTimeout(30, TimeUnit.SECONDS).callTimeout(8, TimeUnit.MINUTES)
        .build()
    val ready = File(context.cacheDir, "instance-update.apk")

    private fun <T> get(path: String, type: String, consume: (Response) -> T): T {
        val url = origin + path
        val cookies = CookieManager.getInstance()
        val session = cookies.getCookie(url)?.takeIf { it.isNotBlank() } ?: throw LoginRequired()
        val request = Request.Builder().url(url).header("Cookie", session)
            .header("Accept-Encoding", "identity").header("Cache-Control", "no-store").build()
        allowed()
        client.newCall(request).execute().use { response ->
            allowed()
            if (response.code == 401 || response.code == 403 || response.isRedirect) throw LoginRequired()
            if (response.code == 404 || response.code == 503) throw UpdateUnavailable()
            if (response.code != 200) throw IOException()
            require(response.header("Content-Type")?.substringBefore(';')?.trim() == type)
            if (cookies.getCookie(url) == session) {
                response.headers("Set-Cookie").forEach { cookies.setCookie(url, it) }
            }
            return consume(response)
        }
    }

    fun check(): UpdatePackage? = get("/api/applications/instance/manifest", "application/json") { response ->
        val source = requireNotNull(response.body).source()
        require(!source.request(64 * 1024L + 1))
        UpdatePackage.parse(JSONObject(source.readUtf8()), origin, installed)
    }

    private fun verifyIdentity(file: File, update: UpdatePackage) {
        val archive = requireNotNull(manager.getPackageArchiveInfo(
            file.absolutePath, PackageManager.GET_SIGNING_CERTIFICATES,
        ))
        update.verifyArchive(archive.identity(), installed)
    }

    fun cached(update: UpdatePackage): Boolean {
        if (!ready.exists()) return false
        try {
            require(ready.length() == update.bytes)
            ready.inputStream().use { update.copyVerified(it, null, allowed) }
            verifyIdentity(ready, update)
            return true
        } catch (_: IllegalArgumentException) {
            ready.delete()
            return false
        }
    }

    fun download(update: UpdatePackage) {
        val staging = File(context.cacheDir, "instance-update-part.apk")
        try {
            get(WebTransfers.INSTANCE_APK, WebTransfers.APK_MIME) { response ->
                require(WebTransfers.installerName(response.header("Content-Disposition"), true) == update.filename)
                val body = requireNotNull(response.body)
                // Alguns proxies entregam em blocos. A contagem efetiva e o hash são obrigatórios.
                require(body.contentLength() == -1L || body.contentLength() == update.bytes)
                staging.outputStream().use { output -> update.copyVerified(body.byteStream(), output, allowed) }
            }
            allowed()
            verifyIdentity(staging, update)
            Files.move(staging.toPath(), ready.toPath(), StandardCopyOption.REPLACE_EXISTING)
        } finally {
            staging.delete()
        }
    }
}
