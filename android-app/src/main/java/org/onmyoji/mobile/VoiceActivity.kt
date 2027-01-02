package org.onmyoji.mobile

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.view.Gravity
import android.widget.*
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.combine
import java.text.DateFormat
import java.util.Date

/** O conteúdo da conversa pertence à WebView. Aqui entram só controles e metadados de áudio. */
class VoiceActivity : Activity() {
    private val scope = MainScope()
    private fun dp(n: Int) = (resources.displayMetrics.density * n).toInt()
    private fun column() = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
    private fun label(value: String, size: Float) = TextView(this).apply {
        text = value
        textSize = size
        setTextColor(getColor(R.color.panel_text))
        gravity = Gravity.CENTER
        setPadding(0, dp(8), 0, dp(8))
    }
    private fun control(title: String, color: Int, click: () -> Unit) = Button(this).apply {
        text = title
        isAllCaps = false
        textSize = 16f
        typeface = Typeface.DEFAULT_BOLD
        minHeight = dp(60)
        setTextColor(if (Color.luminance(color) > 0.179) Color.BLACK else Color.WHITE)
        backgroundTintList = android.content.res.ColorStateList.valueOf(color)
        setOnClickListener { click() }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = column()
        root.setBackgroundColor(getColor(R.color.panel_background))
        root.setOnApplyWindowInsetsListener { v, w ->
            @Suppress("DEPRECATION")
            v.setPadding(dp(14) + w.systemWindowInsetLeft, dp(8) + w.systemWindowInsetTop,
                dp(14) + w.systemWindowInsetRight, dp(8) + w.systemWindowInsetBottom)
            w
        }
        val muted = getColor(R.color.voice_surface)
        val blue = getColor(R.color.voice_action)
        val red = 0xffa3293b.toInt()
        val status = label("", 21f)
        val actions = LinearLayout(this)
        val archive = column()
        val scroll = ScrollView(this).apply { addView(archive) }
        root.addView(status)
        root.addView(actions)
        root.addView(scroll, LinearLayout.LayoutParams(-1, 0, 1f))
        root.addView(control("Encerrar ligação", red) { VoiceService.end(this) })
        setContentView(root)
        val config = VoiceConfig.load(this)
        scope.launch {
            combine(VoiceService.view, VoiceService.clips, VoiceService.state) { ui, clips, state ->
                Triple(ui, clips, state)
            }.collect { (ui, clips, state) ->
                if (state.isEmpty() || state == "closing") { finish(); return@collect }
                status.text = when {
                    ui.held -> "Ligação em espera"
                    ui.muted -> "Microfone silenciado"
                    ui.paused -> if (ui.recording) "Gravação pausada" else "Escuta pausada"
                    ui.recording -> "Gravando • diga “${config.endWord}”"
                    ui.playing != null -> "Reproduzindo"
                    else -> ui.status
                }
                actions.removeAllViews()
                fun action(name: String, key: String, tint: Int = muted) {
                    actions.addView(control(name, tint) { VoiceService.command(key) },
                        LinearLayout.LayoutParams(0, -2, 1f))
                }
                if (!ui.held && !ui.muted && state == "active") {
                    if (ui.recording) {
                        if (ui.paused) action("Retomar", "resume") else action("Pausar", "pause")
                        action("Cancelar", "cancel", red)
                        action("Enviar", "send", blue)
                    } else if (ui.buffered) {
                        action("Descartar cópia", "discard")
                        action("Tentar novamente", "retry", blue)
                    } else {
                        if (ui.paused) action("Gravar", "resume", blue) else action("Pausar escuta", "pause")
                        if (ui.queued) action("Retirar da fila", "queue")
                    }
                }
                archive.removeAllViews()
                archive.addView(label("Áudios da conversa", 15f))
                for (clip in clips) {
                    val owner = if (clip.mine) "Você" else "Agente"
                    val time = DateFormat.getTimeInstance(DateFormat.SHORT).format(Date(clip.time))
                    val playing = clip.attachment == ui.playing
                    val title = (if (playing) "Ⅱ  " else "▶  ") + owner + "  ·  " + time +
                        (ui.durations[clip.attachment]?.let { "  ·  %d:%02d".format(it/60000, it/1000%60) } ?: "") +
                        (if (clip.excerpt) "  ·  Trecho" else "")
                    archive.addView(control(title, if (playing) blue else muted) {
                        VoiceService.command("play", clip.attachment)
                    }.apply {
                        isEnabled = !ui.recording && !ui.held
                        contentDescription = (if (playing) "Pausar" else "Reproduzir") + " áudio de $owner, $time"
                    })
                }
                if (ui.older) archive.addView(control("Carregar anteriores", muted) { VoiceService.command("older") })
            }
        }
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    companion object {
        fun launch(context: Context) = context.startActivity(Intent(context, VoiceActivity::class.java))
    }
}
