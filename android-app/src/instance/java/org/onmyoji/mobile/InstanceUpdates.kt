package org.onmyoji.mobile

import android.app.Activity
import android.app.AlertDialog
import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.media.AudioManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.Build
import android.os.PowerManager
import android.os.SystemClock
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.withContext
import java.io.IOException
import java.lang.ref.WeakReference
import java.util.concurrent.TimeUnit

class InstanceUpdates : PanelUpdates {
    private var opened = false

    override fun authenticated(context: Context) {
        if (opened && Updates.signedIn(context)) return
        opened = true
        val app = context.applicationContext
        val host = WeakReference(context as Activity)
        Updates.preferences(app).edit().putBoolean("signedIn", true).apply()
        Updates.schedule(app)
        if (Updates.mode(app) == UpdateMode.MANUAL) return
        CoroutineScope(Dispatchers.Main).launch {
            val offer = Updates.run(app, UpdateAction.BACKGROUND) ?: return@launch
            val activity = host.get() ?: return@launch
            if (activity.hasWindowFocus() && !activity.isFinishing && !activity.isDestroyed &&
                Updates.signedIn(app) && Updates.safe(app) && !UpdateNotification.enabled(app)) {
                AlertDialog.Builder(activity).setTitle("Atualização disponível")
                    .setMessage(offer.message).setNegativeButton("Mais tarde", null)
                    .setPositiveButton("Ver atualização") { _, _ -> settings(activity) }.show()
            }
        }
    }

    override fun logout(context: Context) {
        opened = false
        Updates.signOut(context)
    }

    override fun settings(context: Context) {
        context.startActivity(Intent(context, UpdateActivity::class.java))
    }
}

class UpdateJob : JobService() {
    private var job: Job? = null
    override fun onStartJob(params: JobParameters): Boolean {
        job = CoroutineScope(Dispatchers.Main).launch {
            try {
                Updates.run(applicationContext, UpdateAction.BACKGROUND)
            } finally {
                if (job === coroutineContext[Job]) {
                    job = null
                    jobFinished(params, false)
                }
            }
        }
        return true
    }

    override fun onStopJob(params: JobParameters): Boolean {
        job?.cancel()
        job = null
        return false
    }
}

internal enum class UpdateAction { BACKGROUND, CHECK, DOWNLOAD, INSTALL }
internal data class UpdateState(
    val message: String = "Verifique se há uma versão nova.",
    val release: UpdatePackage? = null,
    val ready: Boolean = false,
    val busy: Boolean = false,
    val confirmation: Intent? = null,
)

internal object Updates {
    private const val JOB_ID = 4202
    private val lock = Mutex()
    private val state = MutableStateFlow(UpdateState())
    val status: kotlinx.coroutines.flow.StateFlow<UpdateState> get() = state
    @Volatile private var generation = 0L

    fun preferences(context: Context) = context.getSharedPreferences("app_updates", Context.MODE_PRIVATE)
    fun mode(context: Context) = UpdateMode.read(preferences(context).getString("mode", null))
    fun signedIn(context: Context) = preferences(context).getBoolean("signedIn", false)

    fun changeMode(context: Context, mode: UpdateMode) {
        generation++
        preferences(context).edit().putString("mode", mode.name).apply()
        if (mode == UpdateMode.MANUAL) UpdateNotification.clear(context)
        schedule(context)
    }

    fun signOut(context: Context) {
        generation++
        preferences(context).edit().putBoolean("signedIn", false).apply()
        schedule(context)
        UpdateNotification.clear(context)
        state.value = UpdateState("Entre novamente no painel para verificar as atualizações.")
    }

    fun schedule(context: Context) {
        val scheduler = context.getSystemService(JobScheduler::class.java) ?: return
        if (mode(context) == UpdateMode.MANUAL || !signedIn(context)) {
            scheduler.cancel(JOB_ID)
        } else if (scheduler.getPendingJob(JOB_ID) == null) {
            val job = JobInfo.Builder(JOB_ID, ComponentName(context, UpdateJob::class.java))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPeriodic(TimeUnit.HOURS.toMillis(12)).setPersisted(true).build()
            scheduler.schedule(job)
        }
    }

    fun safe(context: Context) = VoiceService.state.value.isEmpty() && !VoiceService.connected.value &&
        context.getSystemService(AudioManager::class.java)?.mode == AudioManager.MODE_NORMAL

    private fun idle(context: Context) = context.getSystemService(PowerManager::class.java)?.isInteractive == false

    fun installationResult(result: UpdateState) { state.value = result }

    suspend fun run(context: Context, action: UpdateAction): UpdateState? {
        val background = action == UpdateAction.BACKGROUND
        val mode = mode(context)
        val epoch = generation
        if (!signedIn(context) || (background && (mode == UpdateMode.MANUAL || !safe(context)))) return null
        if (!lock.tryLock()) return null
        val prior = state.value
        try {
            if (prior.confirmation != null || prior.busy) return null
            if (!safe(context)) {
                state.value = prior.copy(message = "Aguarde o fim da chamada e desconecte o Android Auto.")
                return null
            }
            state.value = UpdateState("Verificando a versão no painel…", busy = true)
            val result = withContext(Dispatchers.IO) {
                val job = currentCoroutineContext()
                val connectivity = requireNotNull(context.getSystemService(ConnectivityManager::class.java))
                val network = connectivity.activeNetwork ?: throw IOException()
                fun wifi() = connectivity.getNetworkCapabilities(network)
                    ?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true
                var nextGuard = 0L
                fun guard() {
                    job.ensureActive()
                    if (generation != epoch || VoiceService.state.value.isNotEmpty() || VoiceService.connected.value)
                        throw UpdateDeferred()
                    val now = SystemClock.elapsedRealtime()
                    if (now >= nextGuard) {
                        if (!safe(context) || network != connectivity.activeNetwork) throw UpdateDeferred()
                        nextGuard = now + 250
                    }
                }
                val source = UpdateSource(context, network, ::guard)
                val release = source.check()
                guard()
                if (release == null) {
                    source.ready.delete()
                    UpdateNotification.clear(context)
                    return@withContext UpdateState("O aplicativo já está atualizado.")
                }
                val cached = source.cached(release)
                val step = when (action) {
                    UpdateAction.BACKGROUND -> mode.backgroundPlan(wifi(), idle(context),
                        Build.VERSION.SDK_INT >= 31 && context.packageManager.canRequestPackageInstalls(), cached)
                    UpdateAction.CHECK -> if (cached) UpdateStep.OFFER else UpdateStep.NOTIFY
                    UpdateAction.DOWNLOAD -> UpdateStep.DOWNLOAD
                    UpdateAction.INSTALL -> UpdateStep.INSTALL
                }
                val version = release.app.version
                if (step == UpdateStep.NOTIFY || (!background && prior.release != release)) {
                    val status = if (cached) "pronta para instalar" else "disponível"
                    return@withContext UpdateState("Versão $version $status.", release, cached)
                }
                if (!cached) {
                    guard()
                    state.value = UpdateState("Baixando a versão $version…", release, busy = true)
                    source.download(release)
                }
                guard()
                if (step == UpdateStep.INSTALL && context.packageManager.canRequestPackageInstalls() &&
                    (!background || idle(context))) {
                    val pending = UpdateState("Enviando a versão $version ao Android…", release, true, busy = true)
                    state.value = pending
                    installPackage(context, source.ready, release, background) {
                        guard()
                        if (!safe(context) || (background && !idle(context))) throw UpdateDeferred()
                    }
                    // O resultado assíncrono pertence ao PackageInstaller, inclusive se já chegou.
                    return@withContext null
                }
                UpdateState("Versão $version pronta para instalar.", release, true)
            }
            if (epoch == generation && result != null) {
                state.value = result
                if (background && result.release != null && safe(context)) {
                    UpdateNotification.show(context, result)
                    return result
                }
            }
        } catch (cancelled: CancellationException) {
            if (epoch == generation && state.value.busy) state.value = prior
            throw cancelled
        } catch (_: LoginRequired) {
            if (epoch == generation) signOut(context)
        } catch (e: Exception) {
            if (epoch == generation) state.value = UpdateState(when (e) {
                is UpdateDeferred -> "Verificação adiada. Tente novamente sem chamada nem Android Auto."
                is UpdateUnavailable -> "A instância ainda não publicou uma versão disponível."
                is IOException -> "Não foi possível concluir. Confira a rede e o espaço livre no aparelho."
                else -> "O Android não pôde validar ou instalar o pacote desta instância."
            })
        } finally {
            lock.unlock()
        }
        return null
    }
}
