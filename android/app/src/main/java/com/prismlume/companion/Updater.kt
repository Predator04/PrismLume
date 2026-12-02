package com.prismlume.companion

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

/**
 * Updates the app from PrismLume's GitHub releases: finds the newest PrismLume.apk, downloads it,
 * checks it against the release's published SHA-256, and opens Android's installer (you tap
 * Install once — Android never lets an app update itself silently outside the Play Store).
 * Every release is signed with the same key, so updates install over the top and keep your settings.
 */
object Updater {
    private const val LATEST = "https://api.github.com/repos/Predator04/PrismLume/releases/latest"

    var latest by mutableStateOf(""); private set          // e.g. "2.30.0"
    var available by mutableStateOf(false); private set
    var busy by mutableStateOf(false); private set
    var progress by mutableFloatStateOf(0f); private set
    var message by mutableStateOf(""); private set
    private var apkUrl = ""
    private var shaUrl = ""

    fun installed(ctx: Context): String =
        runCatching { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName }.getOrNull() ?: "0.0.0"

    private fun parts(v: String) = v.removePrefix("v").split(".").map { it.toIntOrNull() ?: 0 } + listOf(0, 0, 0)

    fun newer(a: String, b: String): Boolean {          // is a newer than b?
        val x = parts(a); val y = parts(b)
        for (i in 0 until 3) if (x[i] != y[i]) return x[i] > y[i]
        return false
    }

    private fun open(url: String, timeoutMs: Int = 15000): HttpURLConnection =
        (URL(url).openConnection() as HttpURLConnection).apply {
            connectTimeout = timeoutMs
            readTimeout = timeoutMs
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "PrismLume-Android")
            setRequestProperty("Accept", "application/vnd.github+json")
        }

    /** Ask GitHub for the newest release. Quietly does nothing when offline. */
    suspend fun check(ctx: Context): Boolean = withContext(Dispatchers.IO) {
        runCatching {
            val c = open(LATEST)
            val json = JSONObject(c.inputStream.bufferedReader().use { it.readText() })
            c.disconnect()
            val tag = json.getString("tag_name").removePrefix("v")
            val assets = json.getJSONArray("assets").objects()
            apkUrl = assets.firstOrNull { it.optString("name") == "PrismLume.apk" }?.optString("browser_download_url") ?: ""
            shaUrl = assets.firstOrNull { it.optString("name") == "PrismLume.apk.sha256" }?.optString("browser_download_url") ?: ""
            latest = tag
            available = apkUrl.isNotEmpty() && newer(tag, installed(ctx))
            message = if (available) "Version $tag is out" else "You have the newest version ($tag)"
            available
        }.getOrElse { message = "Couldn't check for updates (no internet?)"; false }
    }

    /** Download, verify and hand the new version to Android's installer. */
    suspend fun install(ctx: Context) {
        if (busy) return
        if (!available && !check(ctx)) return
        if (Build.VERSION.SDK_INT >= 26 && !ctx.packageManager.canRequestPackageInstalls()) {
            message = "Allow PrismLume to install updates, then come back and tap Update again"
            ctx.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + ctx.packageName))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            return
        }
        busy = true
        progress = 0f
        message = "Downloading version $latest…"
        try {
            val file = withContext(Dispatchers.IO) {
                val dir = File(ctx.cacheDir, "updates").apply { mkdirs(); listFiles()?.forEach { it.delete() } }
                val out = File(dir, "PrismLume-$latest.apk")
                val c = open(apkUrl, 60000)
                val total = c.contentLengthLong.takeIf { it > 0 } ?: -1L
                val md = MessageDigest.getInstance("SHA-256")
                c.inputStream.use { input ->
                    out.outputStream().use { o ->
                        val buf = ByteArray(64 * 1024)
                        var done = 0L
                        while (true) {
                            val n = input.read(buf)
                            if (n < 0) break
                            o.write(buf, 0, n); md.update(buf, 0, n)
                            done += n
                            if (total > 0) progress = done.toFloat() / total
                        }
                    }
                }
                c.disconnect()
                // the release publishes the APK's SHA-256: refuse anything that doesn't match
                if (shaUrl.isNotEmpty()) {
                    val sc = open(shaUrl)
                    val expected = sc.inputStream.bufferedReader().use { it.readText() }.trim().split(Regex("\\s+"))[0].lowercase()
                    sc.disconnect()
                    val got = md.digest().joinToString("") { "%02x".format(it) }
                    if (got != expected) { out.delete(); throw IllegalStateException("the download didn't match its checksum") }
                }
                out
            }
            message = "Opening the installer…"
            val uri = FileProvider.getUriForFile(ctx, ctx.packageName + ".files", file)
            ctx.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK))
            message = "Tap Install to update to $latest"
        } catch (e: Exception) {
            message = "⚠ Update failed: ${e.message}"
        } finally {
            busy = false
        }
    }
}
