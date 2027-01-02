package org.onmyoji.mobile

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.TextView
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.launch
import java.util.Locale

/** Tela exclusiva do celular. A ponte do painel pode abri-la, nunca iniciar uma instalação. */
class UpdateActivity : Activity() {
    private val scope = MainScope()
    private lateinit var message: TextView
    private lateinit var detail: TextView
    private lateinit var modes: RadioGroup
    private lateinit var check: Button
    private lateinit var next: Button

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!Updates.signedIn(this)) {
            startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP))
            finish()
            return
        }
        val gap = (20 * resources.displayMetrics.density).toInt()
        val scroll = ScrollView(this).apply { setBackgroundColor(getColor(R.color.panel_background)) }
        val body = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        fun text(size: Float, value: String = "") = TextView(this).apply {
            textSize = size
            text = value
            setTextColor(getColor(R.color.panel_text))
            setPadding(0, gap / 2, 0, gap / 2)
            body.addView(this)
        }
        fun button(label: String, action: () -> Unit) = Button(this).apply {
            text = label
            isAllCaps = false
            setOnClickListener { action() }
            body.addView(this)
        }
        button("Voltar ao painel") { finish() }
        text(24f, "Atualizações neste aparelho").isAccessibilityHeading = true
        text(16f, getString(R.string.panel_brand) + " · " + BuildConfig.VERSION_NAME)
        message = text(17f).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        detail = text(15f)
        next = button("Instalar") { proceed() }
        check = button("Verificar agora") { request(UpdateAction.CHECK) }
        text(19f, "Atualizações automáticas").isAccessibilityHeading = true
        modes = RadioGroup(this)
        body.addView(modes)
        for (mode in UpdateMode.entries) {
            modes.addView(RadioButton(this).apply {
                id = View.generateViewId()
                text = mode.title + "\n" + mode.summary
                textSize = 16f
                setTextColor(getColor(R.color.panel_text))
                setPadding(gap / 2, gap / 2, 0, gap / 2)
                tag = mode
                isChecked = Updates.mode(this@UpdateActivity) == mode
            })
        }
        modes.setOnCheckedChangeListener { group, id ->
            val selected = group.findViewById<RadioButton>(id)?.tag as? UpdateMode
            if (selected != null && selected != Updates.mode(this)) Updates.changeMode(this, selected)
        }
        text(15f, "As verificações usam o login do painel. Chamadas e Android Auto adiam as atualizações.")
        if (!UpdateNotification.enabled(this)) button("Configurar avisos no Android") {
            startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE, packageName))
        }
        scroll.addView(body)
        ViewCompat.setOnApplyWindowInsetsListener(scroll) { view, window ->
            val insets = window.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            view.setPadding(gap + insets.left, gap + insets.top, gap + insets.right, gap + insets.bottom)
            WindowInsetsCompat.CONSUMED
        }
        setContentView(scroll)
        scope.launch {
            combine(Updates.status, VoiceService.state, VoiceService.connected) { status, _, _ -> status }
                .collect { render(it) }
        }
        if (intent.getBooleanExtra("notice", false) && Updates.status.value == UpdateState()) {
            request(UpdateAction.CHECK)
        }
    }

    override fun onResume() {
        super.onResume()
        if (::message.isInitialized) render(Updates.status.value)
    }

    private fun render(status: UpdateState) {
        val safe = Updates.safe(this) && Updates.signedIn(this)
        message.text = if (safe) status.message else "Volte ao painel após a chamada ou projeção e confira o login."
        val enabled = safe && !status.busy
        for (i in 0 until modes.childCount) modes.getChildAt(i).isEnabled = !status.busy
        val pkg = status.release
        detail.text = pkg?.let {
            String.format(Locale.getDefault(), "%.1f MiB", it.bytes / 1048576.0) +
                if (it.notes.isBlank()) "" else "\n" + it.notes
        }
        detail.visibility = if (pkg != null) View.VISIBLE else View.GONE
        check.isEnabled = enabled && status.confirmation == null
        next.visibility = if (!status.busy && (pkg != null || status.confirmation != null)) View.VISIBLE else View.GONE
        next.isEnabled = enabled
        next.text = when {
            status.confirmation != null -> "Confirmar no Android"
            !status.ready -> "Baixar agora"
            !packageManager.canRequestPackageInstalls() -> "Autorizar instalação no Android"
            else -> "Instalar atualização"
        }
    }

    private fun proceed() {
        val status = Updates.status.value
        if (!Updates.safe(this) || !Updates.signedIn(this) || status.busy) return
        when {
            status.confirmation != null -> runCatching {
                startActivity(status.confirmation)
                Updates.installationResult(UpdateState("Aguardando confirmação do Android."))
            }.onFailure { Updates.installationResult(UpdateState("Verifique a versão para tentar novamente.")) }
            !status.ready -> request(UpdateAction.DOWNLOAD)
            !packageManager.canRequestPackageInstalls() -> runCatching {
                startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:$packageName")))
            }.onFailure { message.text = "O Android não permite instalar aplicativos desta origem." }
            else -> AlertDialog.Builder(this).setTitle("Instalar a atualização?")
                .setMessage("O Android poderá fechar o aplicativo. Salve o que estiver em andamento.")
                .setNegativeButton("Voltar", null)
                .setPositiveButton("Instalar") { _, _ -> request(UpdateAction.INSTALL) }.show()
        }
    }

    private fun request(action: UpdateAction) {
        scope.launch { Updates.run(applicationContext, action) }
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }
}
