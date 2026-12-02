package com.prismlume.companion

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.net.Uri
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.provider.OpenableColumns
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

/**
 * The song show lives here, not in the Song tab: switching tabs, going back to the home screen or
 * turning the screen off doesn't stop it. While a song plays, [SongService] keeps the app alive and
 * shows a "Playing" notification with a Stop button.
 */
object SongPlayer {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    var uri by mutableStateOf<Uri?>(null); private set
    var title by mutableStateOf(""); private set
    var map by mutableStateOf<BeatMap?>(null); private set
    var analysing by mutableStateOf(false); private set
    var progress by mutableFloatStateOf(0f); private set
    var syncing by mutableStateOf(false); private set
    var playing by mutableStateOf(false); private set
    var played by mutableFloatStateOf(0f); private set
    var message by mutableStateOf(""); private set

    private var player: MediaPlayer? = null
    private var job: Job? = null

    fun pick(context: Context, picked: Uri) {
        val ctx = context.applicationContext
        stop(ctx)
        uri = picked
        title = ctx.contentResolver.query(picked, null, null, null, null)?.use { c ->
            val i = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            if (c.moveToFirst() && i >= 0) c.getString(i) else null
        }?.substringBeforeLast('.') ?: "Song"
        map = null
        analysing = true
        progress = 0f
        message = ""
        job = scope.launch {
            map = runCatching {
                withContext(Dispatchers.Default) { BeatAnalyzer.analyze(ctx, picked) { p -> progress = p } }
            }.getOrElse {
                if (it is CancellationException) throw it
                message = "⚠ Couldn't read that song: ${it.message}"; null
            }
            analysing = false
        }
    }

    fun play(context: Context, prefs: Prefs) {
        val ctx = context.applicationContext
        val m = map ?: return
        val u = uri ?: return
        if (playing || syncing) return
        showName = ""
        syncing = true
        message = "Syncing with PrismLume…"
        played = 0f
        job = scope.launch {
            runCatching {
                val api = Api(prefs.server)
                val mp = withContext(Dispatchers.IO) {
                    MediaPlayer().apply {
                        setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                            .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build())
                        setWakeMode(ctx, PowerManager.PARTIAL_WAKE_LOCK)     // keeps going with the screen off
                        setDataSource(ctx, u)
                        prepare()
                    }
                }
                player = mp
                SongService.start(ctx, title)
                val offset = api.clockOffsetMs()                         // server time = phone time + offset
                val startLocal = System.currentTimeMillis() + 2000        // 2 s to get everything ready
                val startServer = (startLocal + offset + prefs.syncNudgeMs) / 1000.0
                // a song show made for this song on the PC (same length)? use it: note by note
                val match = runCatching { api.getArray("/api/sequences").objects() }.getOrDefault(emptyList())
                    .firstOrNull { kotlin.math.abs(it.optDouble("duration") - m.durationS) < 1.5 }
                if (match != null) {
                    api.post("/api/sequence/play", JSONObject().put("name", match.getString("name"))
                        .put("start_at", startServer), 15000)
                } else {
                    val body = JSONObject().put("title", title).put("duration", m.durationS)
                        .put("beats", JSONArray(m.beats)).put("energy", JSONArray(m.energy))
                        .put("step", m.stepS).put("start_at", startServer)
                    api.post("/api/music/song", body, 15000)
                }
                delay(maxOf(0, startLocal - System.currentTimeMillis()))
                mp.setOnCompletionListener { finish(ctx, "Song finished") }
                mp.start()
                syncing = false
                playing = true
                message = if (match != null) "▶ Playing the ${match.optString("title")} light show"
                          else "▶ Playing — the lights follow the beat"
                while (isActive && playing) {
                    played = runCatching { mp.currentPosition / 1000f / m.durationS.toFloat() }.getOrDefault(played)
                    delay(250)
                }
            }.onFailure {
                if (it !is CancellationException) {
                    stop(ctx)
                    message = "⚠ ${it.message}"
                }
            }
        }
    }

    /** Name of the PC song show playing now (streamed from PrismLume), or "" for a song on the phone. */
    var showName by mutableStateOf(""); private set

    /**
     * A song show made on the PC (scripts/sequence_song.py): the phone streams the song from
     * PrismLume and plays it, the lights follow it note by note. Nothing needs copying to the phone.
     */
    fun playShow(context: Context, prefs: Prefs, name: String, showTitle: String, durationS: Double) {
        val ctx = context.applicationContext
        if (playing || syncing || analysing) stop(ctx)
        syncing = true
        showName = name
        title = showTitle
        map = null
        uri = null
        message = "Loading $showTitle from PrismLume…"
        played = 0f
        job = scope.launch {
            runCatching {
                val api = Api(prefs.server)
                val url = prefs.server + "/api/sequence/" + Uri.encode(name) + "/audio"
                val mp = withContext(Dispatchers.IO) {
                    MediaPlayer().apply {
                        setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                            .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build())
                        setWakeMode(ctx, PowerManager.PARTIAL_WAKE_LOCK)
                        setDataSource(ctx, Uri.parse(url), Api.cookieHeaders(prefs.server))   // PIN login, if any
                        prepare()
                    }
                }
                player = mp
                SongService.start(ctx, showTitle)
                message = "Syncing with PrismLume…"
                val offset = api.clockOffsetMs()
                val startLocal = System.currentTimeMillis() + 1500
                val nudge = prefs.syncNudgeMs
                api.post("/api/sequence/play", JSONObject().put("name", name)
                    .put("start_at", (startLocal + offset + nudge) / 1000.0), 15000)
                delay(maxOf(0, startLocal - System.currentTimeMillis()))
                mp.setOnCompletionListener { finish(ctx, "Song finished") }
                mp.start()
                syncing = false
                playing = true
                message = "▶ Playing the $showTitle light show"
                var checks = 0
                while (isActive && playing) {
                    played = runCatching { mp.currentPosition / 1000f / durationS.toFloat() }.getOrDefault(played)
                    // a stream can start a beat late: line the lights up with where the song really is
                    val elapsed = System.currentTimeMillis() - startLocal
                    if ((checks == 0 && elapsed > 2000) || (checks == 1 && elapsed > 12000)) {
                        checks++
                        val songStartLocal = System.currentTimeMillis() - mp.currentPosition
                        runCatching {
                            api.post("/api/sequence/sync", JSONObject()
                                .put("start_at", (songStartLocal + offset + nudge) / 1000.0))
                        }
                    }
                    delay(250)
                }
            }.onFailure {
                if (it !is CancellationException) {
                    stop(ctx)
                    message = "⚠ ${it.message}"
                }
            }
        }
    }

    /** Stop the music here and the song show on the PC. */
    fun stop(context: Context, tellServer: Boolean = true) {
        val ctx = context.applicationContext
        val wasActive = playing || syncing
        job?.cancel()
        job = null
        release()
        syncing = false
        playing = false
        analysing = false
        SongService.stop(ctx)
        if (wasActive) message = "Stopped"
        if (tellServer && wasActive) {
            // the song player's Stop: PrismLume brings back the show that was on before the song
            val server = Prefs(ctx).server
            scope.launch {
                runCatching { Api(server).post("/api/music/song/stop", JSONObject().put("resume", true)) }
            }
        }
    }

    private fun finish(ctx: Context, msg: String) {
        release()
        playing = false
        syncing = false
        played = 1f
        message = msg
        SongService.stop(ctx)
    }

    private fun release() {
        player?.run { runCatching { stop() }; release() }
        player = null
    }
}

/** Foreground service: keeps the song (and its light show) going when the app isn't on screen. */
class SongService : Service() {
    companion object {
        private const val CHANNEL = "prismlume_playing"
        private const val ID = 4242
        private const val ACTION_STOP = "com.prismlume.companion.STOP_SONG"

        fun start(ctx: Context, title: String) {
            val i = Intent(ctx, SongService::class.java).putExtra("title", title)
            runCatching {
                if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(i) else ctx.startService(i)
            }
        }

        fun stop(ctx: Context) {
            runCatching { ctx.stopService(Intent(ctx, SongService::class.java)) }
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            SongPlayer.stop(this)
            stopSelf()
            return START_NOT_STICKY
        }
        val nm = getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(NotificationChannel(CHANNEL, "Song playing", NotificationManager.IMPORTANCE_LOW)
                .apply { description = "Shown while a song plays with the lights" })
        }
        val open = PendingIntent.getActivity(this, 1, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val stop = PendingIntent.getService(this, 2, Intent(this, SongService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n: Notification = NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat)
            .setContentTitle("🎶 ${intent?.getStringExtra("title") ?: "Song"}")
            .setContentText("Playing with the lights")
            .setContentIntent(open)
            .addAction(0, "⏹ Stop", stop)
            .setOngoing(true)
            .setSilent(true)
            .build()
        val type = if (Build.VERSION.SDK_INT >= 29) ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK else 0
        ServiceCompat.startForeground(this, ID, n, type)
        return START_NOT_STICKY
    }
}
