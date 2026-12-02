package com.prismlume.companion

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.util.concurrent.TimeUnit

/** The four kinds of alert you can switch on or off in the app. */
enum class AlertKind(val key: String, val label: String, val serverKinds: Set<String>) {
    SHOW("show", "Show starts / ends", setOf("show_start", "show_end")),
    OFFLINE("offline", "Bulb offline", setOf("offline", "online")),
    RAIN("rain", "Rain heads-up", setOf("rain")),
    UPDATE("update", "Update available", setOf("update"));

    companion object {
        fun forServerKind(kind: String) = entries.firstOrNull { kind in it.serverKinds }
    }
}

object Notify {
    private const val CHANNEL = "prismlume_events"

    fun ensureChannel(ctx: Context) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL, "PrismLume", NotificationManager.IMPORTANCE_DEFAULT).apply {
                    description = "Show started or ended, a bulb offline, rain coming, updates"
                })
        }
    }

    fun canPost(ctx: Context) = Build.VERSION.SDK_INT < 33 ||
        ContextCompat.checkSelfPermission(ctx, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    fun post(ctx: Context, id: Long, title: String, text: String) {
        if (!canPost(ctx)) return
        ensureChannel(ctx)
        val open = PendingIntent.getActivity(ctx, 0, Intent(ctx, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = NotificationCompat.Builder(ctx, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat)
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setContentIntent(open)
            .setAutoCancel(true)
            .build()
        runCatching { NotificationManagerCompat.from(ctx).notify((id % Int.MAX_VALUE).toInt(), n) }
    }

    /** Fetch new events and notify for the kinds that are switched on. Returns how many were shown. */
    suspend fun check(ctx: Context): Int {
        val prefs = Prefs(ctx)
        if (prefs.server.isEmpty()) return 0
        val since = prefs.lastEventId
        val res = Api(prefs.server).get("/api/events?since=${maxOf(since, 0)}")
        val last = res.optLong("last_id", since)
        if (since < 0) {                 // first run: start from now, don't replay old events
            prefs.lastEventId = last
            return 0
        }
        var shown = 0
        for (e in res.getJSONArray("events").objects()) {
            val kind = AlertKind.forServerKind(e.optString("kind"))
            if (kind != null && prefs.notifyOn(kind.key)) {
                post(ctx, e.getLong("id"), e.optString("title"), e.optString("text"))
                shown++
            }
        }
        prefs.lastEventId = last
        return shown
    }

    /** Android runs background checks at most every 15 minutes; the app also checks when opened. */
    fun schedule(ctx: Context) {
        val req = PeriodicWorkRequestBuilder<EventsWorker>(15, TimeUnit.MINUTES)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .build()
        WorkManager.getInstance(ctx).enqueueUniquePeriodicWork("events", ExistingPeriodicWorkPolicy.KEEP, req)
    }
}

class EventsWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result = runCatching { Notify.check(applicationContext) }
        .fold({ Result.success() }, { Result.success() })     // not home / PC off: just try next time
}
