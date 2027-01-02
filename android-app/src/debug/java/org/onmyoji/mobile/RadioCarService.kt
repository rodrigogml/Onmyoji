package org.onmyoji.mobile

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import androidx.car.app.CarAppService
import androidx.car.app.CarContext
import androidx.car.app.CarToast
import androidx.car.app.Screen
import androidx.car.app.ScreenManager
import androidx.car.app.Session
import androidx.car.app.connection.CarConnection
import androidx.car.app.constraints.ConstraintManager
import androidx.car.app.model.Action
import androidx.car.app.model.Header
import androidx.car.app.model.ItemList
import androidx.car.app.model.ListTemplate
import androidx.car.app.model.MessageTemplate
import androidx.car.app.model.ParkedOnlyOnClickListener
import androidx.car.app.model.Row
import androidx.car.app.model.Template
import androidx.car.app.model.Toggle
import androidx.car.app.validation.HostValidator
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

// A chamada pode começar no celular antes da abertura da tela projetada. O
// observador acompanha o processo, inclusive quando o Telecom assume a tela.
class ProjectedApplication : android.app.Application() {
    override fun onCreate() {
        super.onCreate()
        CarConnection(this).type.observeForever {
            VoiceService.connected.value = it == CarConnection.CONNECTION_TYPE_PROJECTION
        }
    }
}

class RadioCarService : CarAppService() {
    override fun createHostValidator(): HostValidator = HostValidator.Builder(this)
        .addAllowedHosts(androidx.car.app.R.array.hosts_allowlist_sample).build()

    override fun onCreateSession(): Session = object : Session() {
        override fun onCreateScreen(intent: Intent): Screen {
            return RadioMenu(carContext).home()
        }
    }
}

private const val NEW = "new"
private const val SETTINGS = "settings"
private const val SKILL_LIMIT = 12
private const val DEFAULT = "Herdar"
private val learningModes = mapOf("auto" to "Automático", "manual" to "Manual",
    "off" to "Desligado", "isolated" to "Isolado")
private val effortNames = mapOf("none" to "Nenhum", "minimal" to "Mínimo", "low" to "Baixo",
    "medium" to "Médio", "high" to "Alto", "xhigh" to "Muito alto", "max" to "Máximo")

private fun String.caption() = replace(Regex("[\\p{Cc}\\p{Cf}\\s]+"), " ").trim().take(60)
private fun JSONArray?.strings(): List<String> =
    if (this == null) emptyList() else List(length()) { getString(it) }

internal data class CarChat(val id: String, val title: String, val updated: Long, val pinned: Boolean) {
    companion object {
        fun from(record: JSONObject): CarChat? {
            if (record.optBoolean("archived") || record.optBoolean("sync_pending")) return null
            return CarChat(record.safeId(), record.string("title").caption().ifEmpty { "Conversa sem título" },
                (record.optDouble("updated_at", 0.0) * 1000).toLong(), record.optBoolean("pinned"))
        }
    }
}

internal class CarDraft {
    private val fields = JSONObject()
    private val captions = mutableMapOf<String, String>()
    val skills = linkedSetOf<String>()
    var planning = false
    var projectModel = ""
        private set
    var works = emptyList<JSONObject>()
        private set

    fun value(key: String) = fields.string(key)
    fun label(key: String, fallback: String = DEFAULT) = captions[key] ?: fallback
    fun select(key: String, value: String = "", label: String = value) {
        if (value.isBlank()) {
            fields.remove(key)
            captions.remove(key)
        } else {
            fields.put(key, value)
            captions[key] = label
        }
    }

    fun project(project: JSONObject?) {
        val id = project?.safeId().orEmpty()
        if (id == value("project_id")) return
        select("project_id", id, project?.string("name").orEmpty())
        projectModel = project?.string("model").orEmpty()
        select("learning_mode")
        model("")
        specialist(null)
        skills.clear()
    }

    fun model(id: String) {
        select("model", id)
        select("reasoning_effort")
        select("service_tier")
    }

    fun specialist(person: JSONObject?) {
        val origin = person?.string("specialist_project_id").orEmpty()
        require(origin.isBlank() || origin == value("project_id"))
        val scope = if (origin.isBlank()) "Global" else "Projeto"
        select("specialist_id", person?.string("specialist_id").orEmpty(), "${person?.string("name")} · $scope")
        select("specialist_project_id", origin)
        select("work_id")
        works = person?.objects("works").orEmpty()
    }

    fun snapshot(): JSONObject = JSONObject(fields.toString()).apply {
        if (skills.isNotEmpty()) put("skill_ids", JSONArray(skills))
        if (planning) put("planning", true)
    }
}

private class Choice(
    val name: String,
    val detail: () -> String = { "" },
    val selected: (() -> Boolean)? = null,
    val apply: () -> Unit,
)

// A primeira tela é a raiz. O quinto template é reservado à confirmação de chamada.
internal fun pageSize(count: Int, limit: Int, level: Int): Int {
    require(level in 1..4 && limit in 2..20)
    if (count <= limit) return count
    val capacity = (level until 4).fold(1) { size, _ -> size * limit }
    return minOf(capacity, maxOf(limit, (count + limit - 1) / limit))
}

private class RadioMenu(private val car: CarContext) {
    private val manager = car.getCarService(ScreenManager::class.java)
    private val limit = car.getCarService(ConstraintManager::class.java)
        .getContentLimit(ConstraintManager.CONTENT_LIMIT_TYPE_LIST).coerceAtMost(20)
    private val origin = Panel.origin(car)
    private val api = origin?.let { RadioApi(car) }

    private fun toast(text: String) = CarToast.makeText(car, text, CarToast.LENGTH_LONG).show()

    private inner class Menu(
        private val title: String,
        private val level: Int,
        private val ready: (() -> Unit)? = null,
        rows: List<Choice>? = null,
        loader: (suspend () -> List<Choice>)? = null,
    ) : Screen(car) {
        private var choices = rows
        private var empty = "Nenhuma opção disponível"

        init {
            if (loader != null) {
                val scope = MainScope()
                lifecycle.addObserver(object : DefaultLifecycleObserver {
                    override fun onCreate(owner: LifecycleOwner) {
                        scope.launch {
                            choices = try {
                                loader()
                            } catch (e: CancellationException) {
                                throw e
                            } catch (e: Exception) {
                                empty = when {
                                    e is RadioError && e.status in listOf(401, 403) ->
                                        "Estacione e entre no painel pelo celular."
                                    else -> "Indisponível. Volte e tente de novo."
                                }
                                emptyList()
                            }
                            invalidate()
                        }
                    }
                    override fun onDestroy(owner: LifecycleOwner) {
                        scope.cancel()
                        if (choices == null) api?.abort()
                    }
                })
            }
        }

        override fun onGetTemplate(): Template {
            val header = Header.Builder().setStartHeaderAction(if (level == 1) Action.APP_ICON else Action.BACK)
                .setTitle(title)
            if (ready != null && choices != null) {
                header.addEndHeaderAction(Action.Builder().setTitle("Ligar").setOnClickListener { ready() }.build())
            }
            val template = ListTemplate.Builder().setHeader(header.build())
            val items = choices ?: return template.setLoading(true).build()
            val list = ItemList.Builder().setNoItemsMessage(empty)
            for (choice in pages(items)) {
                val row = Row.Builder().setTitle(choice.name.caption().ifEmpty { "Opção" })
                choice.detail().caption().takeIf(String::isNotBlank)?.let { row.addText(it) }
                val selected = choice.selected
                if (selected == null) row.setOnClickListener {
                    if (manager.top === this) choice.apply()
                } else row.setToggle(Toggle.Builder { checked ->
                    if (manager.top === this && checked != selected()) choice.apply()
                    invalidate()
                }.setChecked(selected()).build())
                list.addItem(row.build())
            }
            return template.setSingleList(list.build()).build()
        }

        private fun pages(items: List<Choice>): List<Choice> {
            if (items.size <= limit) return items
            val size = pageSize(items.size, limit, level)
            if (size == 1) return items.take(limit - 1) + Choice("Mais opções no celular") {
                toast("Estacione antes de usar o celular.")
            }
            val groups = items.chunked(size)
            val pages = groups.take(limit).mapIndexed { i, group ->
                val range = "${i * size + 1}–${i * size + group.size}"
                Choice("Opções $range", { "${group.first().name.take(22)} … ${group.last().name.take(22)}" }) {
                    manager.push(Menu("$title · $range", level + 1, rows = group))
                }
            }
            return if (groups.size <= limit) pages else pages.dropLast(1) +
                Choice("Mais opções no celular") { toast("Estacione antes de usar o celular.") }
        }
    }

    fun home(): Screen {
        if (api == null || limit < 6) {
            val message = if (api == null) "Estacione e configure o painel no celular."
                else "Esta central não suporta as listas de chamadas."
            return object : Screen(car) {
                override fun onGetTemplate() = MessageTemplate.Builder(message)
                    .setHeader(Header.Builder().setTitle(car.getString(R.string.panel_brand)).setStartHeaderAction(Action.APP_ICON).build()).build()
            }
        }
        return Menu(car.getString(R.string.panel_brand).take(35) + " · Ligações", 1, rows = listOf(
            Choice("Continuar", { "Última conversa ativa" }) { chats("Continuar", latest = true) },
            Choice("Favoritas", { "Conversas fixadas" }) { chats("Favoritas", pinned = true) },
            Choice("Recentes") { chats("Recentes") },
            Choice("Nova conversa") { configure(CarDraft()) }
        ))
    }

    private fun chats(title: String, pinned: Boolean = false, latest: Boolean = false) {
        manager.push(Menu(title, 2, loader = {
            val chats = linkedMapOf<String, CarChat>()
            var cursor = ""
            val wanted = if (latest) 1 else 100
            // O catálogo traz fixadas primeiro. Para obter a mais recente também
            // precisamos consultar a primeira página das não fixadas.
            do {
                val path = "$CHATS?limit=100" + (if (pinned) "&pinned=true" else "") +
                    (if (cursor.isBlank()) "" else "&cursor=${Uri.encode(cursor)}")
                val result = requireNotNull(api).get(path)
                result.objects("conversations").mapNotNull(CarChat::from).forEach { chats[it.id] = it }
                cursor = result.string("next_cursor").takeUnless { it == cursor }.orEmpty()
            } while (cursor.isNotBlank() && chats.values.count { pinned || !it.pinned } < wanted)
            val clock = SimpleDateFormat("dd/MM · HH:mm", Locale.getDefault())
            chats.values.sortedByDescending { it.updated }.take(wanted).map { chat ->
                Choice(chat.title, { "Ligar · ${clock.format(Date(chat.updated))}" }) {
                    confirm(chat.title, JSONObject().put("conversation_id", chat.id))
                }
            }
        }))
    }

    private fun configure(draft: CarDraft) {
        fun picker(label: String, load: suspend RadioApi.() -> List<Choice>) {
            val parent = manager.top.marker
            manager.push(Menu(label, manager.stackSize + 1, loader = {
                requireNotNull(api).load().map { item ->
                    if (item.selected != null) item else Choice(item.name, item.detail) {
                        item.apply()
                        manager.popTo(requireNotNull(parent))
                    }
                }
            }))
        }

        fun projectQuery(key: String) = draft.value("project_id").takeIf { it.isNotEmpty() }
            ?.let { "$key=$it" }.orEmpty()

        suspend fun RadioApi.options(): JSONObject {
            var data = get("$CHATS/options")
            if (data.optBoolean("loading")) {
                delay(800)
                data = get("$CHATS/options")
            }
            check(data.optBoolean("editable") && data.optBoolean("available"))
            return data
        }

        suspend fun RadioApi.model(): JSONObject {
            val data = options()
            val id = draft.value("model").ifEmpty {
                draft.projectModel.ifEmpty { data.getJSONObject("defaults").getString("model") }
            }
            return data.objects("models").first { it.string("id") == id }
        }

        fun preferences() {
            val effort = "reasoning_effort"
            val speed = "service_tier"
            val learning = "learning_mode"
            val rows = listOf(
                Choice("Esforço", { draft.label(effort) }) {
                    picker("Esforço") {
                        listOf(Choice(DEFAULT) { draft.select(effort) }) +
                            model().optJSONArray("reasoning_efforts").strings().map { id ->
                                val caption = effortNames[id] ?: id
                                Choice(caption) { draft.select(effort, id, caption) }
                            }
                    }
                },
                Choice("Velocidade", { draft.label(speed) }) {
                    picker("Velocidade") {
                        listOf(Choice(DEFAULT) { draft.select(speed) },
                            Choice("Padrão") { draft.select(speed, "default", "Padrão") }) +
                            model().objects("service_tiers").filter { it.string("id") != "default" }.map {
                                val id = it.getString("id")
                                val caption = it.string("label").ifEmpty { id }
                                Choice(caption) { draft.select(speed, id, caption) }
                            }
                    }
                },
                Choice("Aprendizado", { draft.label(learning) }) {
                    picker("Aprendizado") {
                        val data = get("$CHATS/learning" + projectQuery("?project"))
                        if (!data.optBoolean("enabled")) emptyList() else {
                            val inherited = learningModes[data.string("inherited")].orEmpty()
                            listOf(Choice(DEFAULT, { inherited }) { draft.select(learning) }) +
                                learningModes.map { (id, caption) ->
                                    Choice(caption) { draft.select(learning, id, caption) }
                                }
                        }
                    }
                },
                Choice("Planejamento", { if (draft.planning) "Ativado" else "Desativado" }) {
                    picker("Planejamento") {
                        val off = Choice("Desativado") { draft.planning = false }
                        if (get("$CHATS?limit=1").optBoolean("planning_available"))
                            listOf(off, Choice("Ativado") { draft.planning = true }) else listOf(off)
                    }
                }
            )
            manager.push(Menu("Ajustes", 3, rows = rows).apply { marker = SETTINGS })
        }

        val fields = listOf(
            Choice("Projeto", { draft.label("project_id", "Sem projeto") }) {
                picker("Projeto") {
                    listOf(Choice("Sem projeto") { draft.project(null) }) +
                        get("/api/projects").objects("projects").filterNot { it.optBoolean("archived") }
                            .map { project ->
                                project.safeId()
                                Choice(project.getString("name")) { draft.project(project) }
                            }
                }
            },
            Choice("Modelo", { draft.label("model") }) {
                picker("Modelo") {
                    listOf(Choice(DEFAULT) { draft.model("") }) + options().objects("models").map {
                        val id = it.getString("id")
                        Choice(id) { draft.model(id) }
                    }
                }
            },
            Choice("Especialista", { draft.label("specialist_id", "Shikigami") }) {
                picker("Especialista") {
                    val data = get("/api/specialists" + projectQuery("?project_id"))
                    val people = if (data.optBoolean("enabled")) data.objects("specialists") else emptyList()
                    listOf(Choice("Shikigami") { draft.specialist(null) }) + people.mapNotNull { person ->
                        val project = person.string("specialist_project_id")
                        if (project.isNotEmpty() && project != draft.value("project_id")) return@mapNotNull null
                        Choice(person.getString("name"), { if (project.isEmpty()) "Global" else "Do projeto" }) {
                            draft.specialist(person)
                        }
                    }
                }
            },
            Choice("Trabalho", { draft.label("work_id", "Sem trabalho específico") }) {
                if (draft.value("specialist_id").isEmpty()) toast("Escolha um especialista primeiro.")
                else picker("Trabalho") {
                    listOf(Choice("Sem trabalho específico") { draft.select("work_id") }) + draft.works.map {
                        val id = it.getString("work_id")
                        Choice(id, { it.string("description") }) { draft.select("work_id", id) }
                    }
                }
            },
            Choice("Skills", { "${draft.skills.size} selecionadas" }) {
                picker("Skills") {
                    val path = "$CHATS/options?extensions=1" + projectQuery("&project")
                    val data = get(path).getJSONObject("skills")
                    check(data.optBoolean("available"))
                    data.objects("items").map { skill ->
                        val id = skill.safeId()
                        Choice(skill.string("title").ifEmpty { skill.getString("name") },
                            selected = { id in draft.skills }) {
                            if (!draft.skills.remove(id)) {
                                if (draft.skills.size < SKILL_LIMIT) draft.skills.add(id)
                                else toast("Escolha até $SKILL_LIMIT skills.")
                            }
                        }
                    }
                }
            },
            Choice("Ajustes", { "Esforço, velocidade, aprendizado e plano" }) { preferences() }
        )
        manager.push(Menu("Nova conversa", 2, ready = {
            confirm(draft.label("specialist_id", "Nova conversa"), draft.snapshot())
        }, rows = fields).apply { marker = NEW })
    }

    private fun confirm(title: String, draft: JSONObject) {
        if (VoiceService.state.value.isNotEmpty()) return toast("Já existe uma ligação em andamento.")
        manager.push(object : Screen(car) {
            private fun hasMic() =
                car.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

            override fun onGetTemplate(): Template {
                val button = Action.Builder()
                if (hasMic()) {
                    button.setTitle("Ligar").setOnClickListener {
                        if (manager.top !== this || !lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED))
                            return@setOnClickListener
                        if (Panel.origin(car) != origin || !VoiceService.connected.value || !hasMic()) {
                            toast("Confira a conexão e o microfone após estacionar.")
                        } else if (VoiceService.state.value.isEmpty()) {
                            try {
                                VoiceService.start(car, draft)
                                manager.popToRoot()
                            } catch (_: RuntimeException) {
                                toast("Estacione e inicie a ligação pelo celular.")
                            }
                        }
                    }
                } else {
                    button.setTitle("Autorizar").setOnClickListener(ParkedOnlyOnClickListener.create {
                        try {
                            car.requestPermissions(listOf(Manifest.permission.RECORD_AUDIO)) { _, _ ->
                                if (!hasMic()) toast("Permita o microfone no celular após estacionar.")
                                invalidate()
                            }
                        } catch (_: RuntimeException) {
                            toast("Quando estacionar, permita o microfone no celular.")
                        }
                    })
                }
                // Texto estável ao receber a permissão. Só o botão muda no quinto template.
                return MessageTemplate.Builder("O microfone ficará ativo durante a ligação.")
                    .setHeader(Header.Builder().setTitle(title).setStartHeaderAction(Action.BACK).build())
                    .addAction(button.build()).build()
            }
        })
    }
}
