package org.onmyoji.mobile

import android.Manifest
import android.annotation.SuppressLint
import androidx.activity.ComponentActivity
import androidx.activity.addCallback
import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.View
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.TextView
import android.webkit.CookieManager
import android.webkit.PermissionRequest
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.EditText
import android.widget.Toast
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.webkit.JavaScriptReplyProxy
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.launch
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import org.json.JSONObject

object Panel {
    private const val NAME = "panel"
    private const val KEY = "origin"
    private fun prefs(context: Context) = context.getSharedPreferences(NAME, Context.MODE_PRIVATE)
    val fixed get() = BuildConfig.PANEL_ORIGIN.isNotEmpty()
    fun origin(context: Context): String? = if (fixed) canonical(BuildConfig.PANEL_ORIGIN)
        else prefs(context).getString(KEY, null)?.let(::canonical)
    fun configure(context: Context, value: String) {
        check(!fixed)
        prefs(context).edit().putString(KEY, requireNotNull(canonical(value))).apply()
    }

    internal fun canonical(value: String): String? {
        val input = value.trim()
        if ('\\' in input || input.any { it.isWhitespace() || it.isISOControl() } ||
            !input.startsWith("https://", true) || '@' in input ||
            '/' in input.drop(8).removeSuffix("/") || '%' in input) return null
        val url = input.toHttpUrlOrNull() ?: return null
        if (!url.isHttps || url.encodedPath != "/" || url.query != null || url.fragment != null) return null
        return url.toString().removeSuffix("/")
    }

    internal fun trusted(link: String, origin: String): Boolean {
        if ('\\' in link || link.any(Char::isISOControl)) return false
        val url = link.toHttpUrlOrNull() ?: return false
        return url.username.isEmpty() && url.password.isEmpty() &&
            url.newBuilder().encodedPath("/").query(null).fragment(null).build().toString() == "$origin/"
    }

    internal fun panel(link: String, origin: String): Boolean =
        trusted(link, origin) && link.toHttpUrlOrNull()?.encodedPath in setOf("/", "/index.php")
}

/** A distribuição universal não inclui o instalador nem suas permissões. */
internal interface PanelUpdates {
    fun authenticated(context: Context)
    fun logout(context: Context)
    fun settings(context: Context)
}

class MainActivity : ComponentActivity() {
    private val scope = MainScope()
    private lateinit var origin: String
    private lateinit var browser: WebView
    private lateinit var transfers: WebTransfers
    private var bridge: JavaScriptReplyProxy? = null
    private var permission: ((Boolean) -> Unit)? = null
    private var page = 0
    private var failed = false
    private val updates by lazy {
        if (!BuildConfig.DIRECT_UPDATE || !Panel.fixed) null else Class.forName("org.onmyoji.mobile.InstanceUpdates")
            .getDeclaredConstructor().newInstance() as PanelUpdates
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        NotificationChannels.ensure(this)
        val saved = Panel.origin(this)
        if (saved == null) configure() else open(saved)
    }

    private fun configure() {
        setContentView(R.layout.panel_connect)
        val screen = requireViewById<View>(R.id.connect_scroll)
        val form = requireViewById<View>(R.id.connect_form)
        val field = requireViewById<EditText>(R.id.connect_url)
        val action = requireViewById<Button>(R.id.connect_button)
        val error = requireViewById<TextView>(R.id.connect_error)
        val maxWidth = (488 * resources.displayMetrics.density).toInt()
        screen.addOnLayoutChangeListener { view, _, _, _, _, _, _, _, _ ->
            val targetWidth = minOf(maxWidth, view.width - view.paddingLeft - view.paddingRight)
            if (targetWidth > 0 && form.layoutParams.width != targetWidth) {
                form.layoutParams = form.layoutParams.apply { width = targetWidth }
            }
        }
        ViewCompat.setOnApplyWindowInsetsListener(screen) { view, insets ->
            val p = insets.getInsets(WindowInsetsCompat.Type.systemBars() or
                WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
            view.setPadding(p.left, p.top, p.right, p.bottom)
            WindowInsetsCompat.CONSUMED
        }
        ViewCompat.requestApplyInsets(screen)
        Panel.origin(this)?.let {
            field.setText(it)
            field.setSelection(it.length)
            action.setText(R.string.panel_retry)
        }
        if (Panel.fixed) {
            field.isEnabled = false
            action.isEnabled = Panel.origin(this) != null
        }
        if (failed) {
            error.setText(R.string.panel_error)
            error.visibility = View.VISIBLE
        }
        field.setOnEditorActionListener { _, code, _ ->
            code == EditorInfo.IME_ACTION_GO && action.performClick()
        }
        action.setOnClickListener {
            val url = if (Panel.fixed) Panel.origin(this) else Panel.canonical(field.text.toString())
            if (url == null) {
                error.setText(R.string.panel_invalid)
                error.visibility = View.VISIBLE
                field.requestFocus()
                return@setOnClickListener
            }
            if (Panel.origin(this) != url) {
                if (VoiceService.state.value.isNotEmpty()) {
                    message("Encerre a ligação antes de trocar de endereço.")
                    return@setOnClickListener
                }
                NotificationChannels.register(this, "")
                Panel.configure(this, url)
            }
            action.isEnabled = false
            ViewCompat.getWindowInsetsController(field)?.hide(WindowInsetsCompat.Type.ime())
            if (::browser.isInitialized) recreate() else open(url)
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun open(url: String) {
        origin = url
        transfers = WebTransfers(this, scope, origin)
        browser = WebView(this).apply {
            setBackgroundColor(getColor(R.color.panel_background))
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                allowFileAccess = false
                allowContentAccess = false
                mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
                javaScriptCanOpenWindowsAutomatically = false
                mediaPlaybackRequiresUserGesture = false
                safeBrowsingEnabled = true
            }
            CookieManager.getInstance().setAcceptThirdPartyCookies(this, false)
            ViewCompat.setOnApplyWindowInsetsListener(this) { view, insets ->
                val p = insets.getInsets(WindowInsetsCompat.Type.systemBars() or
                    WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
                view.setPadding(p.left, p.top, p.right, p.bottom)
                WindowInsetsCompat.CONSUMED
            }
            webViewClient = navigation
            webChromeClient = chrome
            setDownloadListener { link, _, disposition, mime, _ -> transfers.attachment(link, disposition, mime) }
        }
        setContentView(browser)
        onBackPressedDispatcher.addCallback(this) {
            if (browser.canGoBack()) browser.goBack() else finish()
        }
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            WebViewCompat.addWebMessageListener(browser, "OnmyojiNative", setOf(origin)) { view, message, source, main, proxy ->
                if (main && Panel.canonical(source.toString()) == origin &&
                    Panel.panel(view.url.orEmpty(), origin) && message.type == androidx.webkit.WebMessageCompat.TYPE_STRING) {
                    val data = message.data
                    if (data != null && data.length <= 150000) receive(data, proxy)
                }
            }
            scope.launch {
                combine(VoiceService.state, VoiceService.connected) { _, _ -> state() }.collect { emit("state", it) }
            }
        } else message("Atualize o Android System WebView para usar as funções nativas.")
        val incoming = intent
        if (incoming.action == Intent.ACTION_SEND || incoming.action == Intent.ACTION_SEND_MULTIPLE ||
            incoming.action == NOTICE) setIntent(Intent.makeMainActivity(componentName))
        route(incoming)
        if (incoming.action != NOTICE) browser.loadUrl("$origin/")
    }

    private val navigation = object : WebViewClient() {
        override fun onPageStarted(view: WebView, url: String, favicon: android.graphics.Bitmap?) {
            page++
            bridge = null
            transfers.detach()
            failed = false
            if (!Panel.trusted(url, origin)) view.stopLoading()
        }

        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val uri = request.url
            if (Panel.trusted(uri.toString(), origin)) return false
            if (request.isForMainFrame && request.hasGesture() && uri.scheme in setOf("https", "http", "mailto", "tel")) {
                runCatching { startActivity(Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE)) }
                    .onFailure { message("Não há aplicativo para abrir esse endereço.") }
            }
            return true
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (!request.isForMainFrame || failed || isFinishing || isDestroyed) return
            failed = true
            bridge = null
            configure()
        }
    }

    private val chrome = object : WebChromeClient() {
        override fun onPermissionRequest(request: PermissionRequest) {
            if (Panel.canonical(request.origin.toString()) != origin || !Panel.panel(browser.url.orEmpty(), origin)
                || !hasWindowFocus()
                || request.resources.toList() != listOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE)
                || VoiceService.state.value.isNotEmpty()) return request.deny()
            val current = page
            ask(Manifest.permission.RECORD_AUDIO) {
                if (it && current == page) request.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE))
                else request.deny()
            }
        }

        override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams) =
            Panel.panel(view.url.orEmpty(), origin) && transfers.pick(callback, params)
    }

    private fun ask(name: String, done: (Boolean) -> Unit) {
        if (checkSelfPermission(name) == PackageManager.PERMISSION_GRANTED) return done(true)
        if (permission != null || isFinishing) return done(false)
        permission = done
        requestPermissions(arrayOf(name), 1)
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        val callback = permission
        permission = null
        callback?.invoke(grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED)
    }

    private fun state() = JSONObject().put("call", VoiceService.state.value)
        .put("car", BuildConfig.CAR && VoiceService.connected.value).put("share", transfers.pending())
        .put("notices", NotificationChannels.allowed(this))

    internal fun emit(event: String, data: JSONObject = JSONObject()) {
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) return
        bridge?.postMessage(JSONObject().put("event", event).put("data", data).toString())
    }

    private fun receive(raw: String, reply: JavaScriptReplyProxy) {
        val request = runCatching { JSONObject(raw) }.getOrNull() ?: return
        val id = request.optInt("id", -1)
        val method = request.optString("method")
        if (request.optInt("v") != 1 || id < 0 || (method != "hello" && bridge !== reply)) return
        val data = request.optJSONObject("params") ?: JSONObject()
        val current = page
        fun result(value: JSONObject? = JSONObject(), error: String? = null) {
            if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) return
            if (current != page || isDestroyed) return
            val response = JSONObject().put("id", id).put("result", value).put("error", error)
            reply.postMessage(response.toString())
        }
        scope.launch {
            if (current != page || isFinishing || isDestroyed) return@launch
            try {
                when (method) {
                    "hello" -> {
                        bridge = reply
                        val available = JSONObject().put("androidAuto", BuildConfig.CAR)
                            .put("instanceUpdates", updates != null)
                        for (cap in listOf("audioRecorder", "audioPlayer", "voiceCall",
                            "notifications", "downloads", "sharing")) available.put(cap, true)
                        result(state().put("version", 1).put("capabilities", available))
                        updates?.authenticated(this@MainActivity)
                    }
                    "updates.settings" -> {
                        if (updates == null || !hasWindowFocus()) return@launch result(null, "Abra o aplicativo para ajustar as atualizações.")
                        updates?.settings(this@MainActivity)
                        result()
                    }
                    "voice.get" -> result(VoiceConfig.load(this@MainActivity).toJson())
                    "voice.save" -> result(VoiceConfig.save(this@MainActivity, data).toJson())
                    "voice.start" -> {
                        if (!hasWindowFocus()) return@launch result(null, "Abra o aplicativo para iniciar a ligação.")
                        val start = {
                            if (VoiceService.state.value.isEmpty()) VoiceService.start(this@MainActivity, data)
                            VoiceActivity.launch(this@MainActivity)
                            result()
                        }
                        if (VoiceService.state.value.isNotEmpty()) start()
                        else AlertDialog.Builder(this@MainActivity).setTitle("Ligar para o Shikigami?")
                            .setMessage("O microfone ficará ativo durante a ligação. As falas concluídas serão enviadas a $origin.")
                            .setNegativeButton("Cancelar") { _, _ -> result(null, "Ligação cancelada.") }
                            .setOnCancelListener { result(null, "Ligação cancelada.") }
                            .setPositiveButton("Ligar") { _, _ ->
                                ask(Manifest.permission.RECORD_AUDIO) { granted ->
                                    if (!granted || current != page) result(null, "O microfone não está disponível.")
                                    else runCatching(start).onFailure { result(null, "Falha ao iniciar a ligação.") }
                                }
                            }.show()
                    }
                    "voice.end" -> { VoiceService.end(this@MainActivity); result() }
                    "notice.permission" -> {
                        if (Build.VERSION.SDK_INT >= 33) ask(Manifest.permission.POST_NOTIFICATIONS) { result(state()) }
                        else result(state())
                    }
                    "notice.settings" -> { NotificationChannels.settings(this@MainActivity, data.getString("channel")); result() }
                    "notice.device" -> { NotificationChannels.register(this@MainActivity, data.getString("device")); result() }
                    "notice.post" -> {
                        val conversation = data.optString("conversation").takeIf { it.isNotEmpty() }
                        val key = data.getString("id")
                        require(Regex("[a-zA-Z0-9_-]{24}").matches(key))
                        NotificationChannels.post(this@MainActivity,
                            if (conversation != null) NotificationChannels.CONVERSATIONS else NotificationChannels.EVENTS,
                            key, conversation)
                        result()
                    }
                    "share.read" -> result(transfers.readShare())
                    "share.done" -> { transfers.discard(); result() }
                    "download.blob" -> {
                        val mime = data.optString("mime").takeIf { it == "application/octet-stream" } ?: "text/markdown"
                        transfers.download(null, data.getString("name"), mime)
                        result()
                    }
                    "download.write" -> { transfers.writeBlob(data.getString("data"), data.getBoolean("last")); result() }
                    "logout" -> {
                        updates?.logout(applicationContext)
                        if (VoiceService.state.value.isNotEmpty()) VoiceService.end(this@MainActivity)
                        NotificationChannels.register(this@MainActivity, "")
                        transfers.discard()
                        result()
                    }
                    else -> result(null, "Recurso indisponível.")
                }
            } catch (e: Exception) {
                val hint = if (method == "voice.save" && e is IllegalArgumentException) e.message else null
                result(null, hint ?: "Não foi possível concluir a operação no Android.")
            }
        }
    }

    internal fun message(text: String) { Toast.makeText(this, text, Toast.LENGTH_LONG).show() }

    private fun route(incoming: Intent) {
        when (incoming.action) {
            Intent.ACTION_SEND, Intent.ACTION_SEND_MULTIPLE -> transfers.receive(incoming) { emit("share") }
            NOTICE -> {
                val target = incoming.getStringExtra("conversation")?.takeIf { it.matches(Regex("[a-zA-Z0-9_-]{16,64}")) }
                browser.loadUrl(if (target == null) "$origin/?section=notificacoes" else "$origin/?section=conversas&conversation=$target")
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (::browser.isInitialized) route(intent) else setIntent(intent)
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (::transfers.isInitialized) transfers.result(requestCode, resultCode, data)
    }

    override fun onResume() {
        super.onResume()
        if (::browser.isInitialized) {
            browser.onResume()
            emit("state", state())
        }
    }

    override fun onPause() {
        if (::browser.isInitialized) {
            browser.onPause()
            CookieManager.getInstance().flush()
        }
        super.onPause()
    }

    override fun onDestroy() {
        page++
        bridge = null
        scope.cancel()
        if (::browser.isInitialized) {
            transfers.detach()
            transfers.discard()
            browser.destroy()
        }
        super.onDestroy()
    }

    private companion object {
        const val NOTICE = "org.onmyoji.mobile.NOTICE"
    }
}
