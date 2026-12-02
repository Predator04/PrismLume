package com.prismlume.companion

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.net.CookieHandler
import java.net.CookieManager
import java.net.HttpURLConnection
import java.net.URL

/** Saved settings: which PrismLume to talk to, what to notify about, the song sync nudge. */
class Prefs(ctx: Context) {
    private val p = ctx.getSharedPreferences("prismlume", Context.MODE_PRIVATE)

    var server: String
        get() = p.getString("server", "") ?: ""
        set(v) = p.edit().putString("server", normalizeServer(v)).apply()

    var lastEventId: Long
        get() = p.getLong("last_event", -1L)
        set(v) = p.edit().putLong("last_event", v).apply()

    /** extra delay (ms) before the lights, e.g. for a Bluetooth speaker or FM transmitter that lags */
    var syncNudgeMs: Int
        get() = p.getInt("sync_nudge", 0)
        set(v) = p.edit().putInt("sync_nudge", v).apply()

    fun notifyOn(kind: String): Boolean = p.getBoolean("notify_$kind", true)
    fun setNotify(kind: String, on: Boolean) = p.edit().putBoolean("notify_$kind", on).apply()

    companion object {
        /** "192.168.1.8:8815", "http://192.168.1.8:8815/layout" -> "http://192.168.1.8:8815" */
        fun normalizeServer(raw: String): String {
            var s = raw.trim()
            if (s.isEmpty()) return ""
            if (!s.startsWith("http://") && !s.startsWith("https://")) s = "http://$s"
            val u = runCatching { URL(s) }.getOrNull() ?: return s.trimEnd('/')
            val port = if (u.port != -1) ":${u.port}" else ""
            return "${u.protocol}://${u.host}$port"
        }
    }
}

class ApiException(msg: String) : Exception(msg)

/** Tiny HTTP client for PrismLume's JSON API (keeps the PIN login cookie). */
class Api(private val base: String) {
    companion object {
        /** The PIN login cookie as a header, for requests made outside this client (the song stream). */
        fun cookieHeaders(base: String): Map<String, String> {
            val store = (CookieHandler.getDefault() as? CookieManager)?.cookieStore ?: return emptyMap()
            val cookies = runCatching { store.get(java.net.URI(base)) }.getOrDefault(emptyList())
            return if (cookies.isEmpty()) emptyMap() else mapOf("Cookie" to cookies.joinToString("; ") { "${it.name}=${it.value}" })
        }
    }

    init {
        if (CookieHandler.getDefault() == null) CookieHandler.setDefault(CookieManager())
    }

    suspend fun get(path: String, timeoutMs: Int = 6000): JSONObject =
        runCatching { JSONObject(request("GET", path, null, timeoutMs)) }.getOrElse {
            if (it is ApiException) throw it else JSONObject()
        }
    suspend fun getArray(path: String, timeoutMs: Int = 6000): JSONArray =
        runCatching { JSONArray(request("GET", path, null, timeoutMs)) }.getOrElse {
            if (it is ApiException) throw it else JSONArray()
        }
    suspend fun post(path: String, body: JSONObject = JSONObject(), timeoutMs: Int = 8000): JSONObject =
        runCatching { JSONObject(request("POST", path, body, timeoutMs)) }.getOrElse {
            if (it is ApiException) throw it else JSONObject()
        }

    private suspend fun request(method: String, path: String, body: JSONObject?, timeoutMs: Int): String =
        withContext(Dispatchers.IO) {
            if (base.isEmpty()) throw ApiException("Set your PrismLume address first")
            val c = (URL(base + path).openConnection() as HttpURLConnection).apply {
                requestMethod = method
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                setRequestProperty("Accept", "application/json")
                if (body != null) {
                    doOutput = true
                    setRequestProperty("Content-Type", "application/json")
                }
            }
            try {
                if (body != null) c.outputStream.use { it.write(body.toString().toByteArray()) }
                val code = c.responseCode
                val text = (if (code in 200..299) c.inputStream else c.errorStream)
                    ?.bufferedReader()?.use { it.readText() } ?: ""
                if (code == 401) throw ApiException("PIN required — enter your PrismLume PIN in Settings")
                if (code !in 200..299) {
                    val err = runCatching { JSONObject(text).optString("error") }.getOrNull()
                    throw ApiException(if (err.isNullOrEmpty()) "HTTP $code" else err)
                }
                text
            } catch (e: ApiException) {
                throw e
            } catch (e: Exception) {
                throw ApiException("Can't reach PrismLume at $base — is the PC on and the phone on the same Wi-Fi?")
            } finally {
                c.disconnect()
            }
        }

    /**
     * Offset (ms) to add to this phone's clock to get PrismLume's clock. Takes the quickest of a few
     * round trips, so the song and the lights start together.
     */
    suspend fun clockOffsetMs(samples: Int = 6): Long {
        var best = Long.MAX_VALUE
        var offset = 0L
        repeat(samples) {
            val t0 = System.currentTimeMillis()
            val server = (get("/ping", 3000).getDouble("time") * 1000).toLong()
            val t1 = System.currentTimeMillis()
            val rtt = t1 - t0
            if (rtt < best) {
                best = rtt
                offset = server - (t0 + t1) / 2
            }
        }
        return offset
    }
}

fun JSONArray.objects(): List<JSONObject> = (0 until length()).map { getJSONObject(it) }
