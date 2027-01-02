package org.onmyoji.mobile

import org.json.JSONObject
import java.io.InputStream
import java.io.OutputStream
import java.security.MessageDigest

internal enum class UpdateMode(val title: String, val summary: String) {
    MANUAL("Manual", "Verifique quando quiser nesta tela."),
    NOTIFY("Apenas avisar", "Avise quando houver uma versão nova. Você escolhe quando baixar."),
    WIFI("Baixar por Wi-Fi", "Baixe por Wi-Fi e avise quando estiver pronta para instalar."),
    AUTO("Automático", "Use a rede disponível, inclusive dados móveis. Instale em repouso se o Android permitir."),
    ;

    fun backgroundPlan(wifi: Boolean, idle: Boolean, canInstall: Boolean, downloaded: Boolean) = when {
        this == MANUAL -> UpdateStep.NONE
        this == AUTO && idle && canInstall -> UpdateStep.INSTALL
        downloaded -> UpdateStep.OFFER
        this == AUTO || (this == WIFI && wifi) -> UpdateStep.DOWNLOAD
        else -> UpdateStep.NOTIFY
    }

    companion object {
        fun read(value: String?) = entries.firstOrNull { it.name == value } ?: WIFI
    }
}

internal enum class UpdateStep { NONE, NOTIFY, DOWNLOAD, OFFER, INSTALL }

internal data class AppIdentity(
    val applicationId: String,
    val code: Long,
    val version: String,
    val certificate: String,
)

internal data class UpdatePackage(
    val app: AppIdentity,
    val bytes: Long,
    val hash: String,
    val filename: String,
    val notes: String,
) {
    fun verifyArchive(archive: AppIdentity, installed: AppIdentity) {
        require(archive == app && installed.applicationId == archive.applicationId &&
            archive.certificate == installed.certificate && archive.code > installed.code)
    }

    fun copyVerified(source: InputStream, target: OutputStream?, allowed: () -> Unit) {
        val digest = MessageDigest.getInstance("SHA-256")
        val buffer = ByteArray(64 * 1024)
        var total = 0L
        while (true) {
            allowed()
            val count = source.read(buffer)
            if (count == -1) break
            total += count
            require(total <= bytes)
            digest.update(buffer, 0, count)
            target?.write(buffer, 0, count)
        }
        require(total == bytes && digest.digest().hex() == hash)
    }

    companion object {
        private val digest = Regex("[a-f0-9]{64}")
        private val semver = Regex("""(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}""")

        fun parse(json: JSONObject, origin: String, installed: AppIdentity): UpdatePackage? {
            fun number(name: String): Long = when (val n = json.get(name)) {
                is Int -> n.toLong()
                is Long -> n
                else -> throw IllegalArgumentException()
            }
            fun text(name: String) = requireNotNull(json.opt(name) as? String)
            val code = number("versionCode")
            val version = text("version")
            val certificate = text("certificateSha256")
            val filename = text("file")
            val bytes = number("bytes")
            val hash = text("sha256")
            require(Panel.canonical(text("origin")) == origin && text("applicationId") == installed.applicationId)
            require(digest.matches(certificate) && certificate == installed.certificate && digest.matches(hash))
            require(bytes in 1..(512L * 1024 * 1024) && code in 1..2_100_000_000L)
            require(semver.matches(version) && filename.length <= 150 && filename.endsWith("-$version.apk") &&
                Regex("[a-zA-Z0-9_-]+").matches(filename.removeSuffix("-$version.apk")))
            if (code <= installed.code) return null
            return UpdatePackage(AppIdentity(installed.applicationId, code, version, certificate),
                bytes, hash, filename, text("notes").take(2048))
        }
    }
}

internal fun ByteArray.hex(): String = joinToString("") { "%02x".format(it) }
