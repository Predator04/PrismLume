package com.prismlume.companion

import android.Manifest
import android.media.MediaPlayer
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.OpenableColumns
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

private val Accent = Color(0xFF6B8CFF)
private val CardBg = Color(0xFF121833)
private val Dim = Color(0xFF9AA3C7)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Notify.ensureChannel(this)
        Notify.schedule(this)
        setContent {
            MaterialTheme(colorScheme = darkColorScheme(primary = Accent, background = Color(0xFF070A16),
                surface = CardBg, onSurface = Color.White)) {
                App()
            }
        }
    }
}

@Composable
fun App() {
    val ctx = LocalContext.current
    val prefs = remember { Prefs(ctx) }
    var tab by remember { mutableIntStateOf(if (prefs.server.isEmpty()) 2 else 0) }
    val askNotify = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {}
    LaunchedEffect(Unit) {
        if (Build.VERSION.SDK_INT >= 33 && !Notify.canPost(ctx)) askNotify.launch(Manifest.permission.POST_NOTIFICATIONS)
        runCatching { Notify.check(ctx) }        // catch up on alerts whenever the app opens
        Updater.check(ctx)                        // a newer app on GitHub? (shows a card on the Lights tab)
    }
    Column(Modifier.fillMaxSize().background(Color(0xFF070A16)).statusBarsPadding()) {
        Header()
        Box(Modifier.weight(1f)) {
            when (tab) {
                0 -> LightsScreen(prefs)
                1 -> SongScreen(prefs)
                else -> SettingsScreen(prefs) { tab = 0 }
            }
        }
        NavigationBar(containerColor = Color(0xFF0C1026)) {
            listOf("💡" to "Lights", "🎶" to "Song", "⚙️" to "Settings").forEachIndexed { i, (icon, label) ->
                NavigationBarItem(selected = tab == i, onClick = { tab = i },
                    icon = { Text(icon, fontSize = 20.sp) }, label = { Text(label) })
            }
        }
    }
}

@Composable
fun Header() {
    Row(Modifier.fillMaxWidth().padding(16.dp, 14.dp, 16.dp, 6.dp), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.width(28.dp).height(28.dp).background(
            Brush.linearGradient(listOf(Color(0xFF6B8CFF), Color(0xFFB86BFF), Color(0xFF2AD3B9))),
            RoundedCornerShape(8.dp)))
        Spacer(Modifier.width(10.dp))
        Text("PrismLume", fontSize = 22.sp, fontWeight = FontWeight.Bold, color = Color.White)
    }
}

@Composable
fun Section(title: String, content: @Composable () -> Unit) {
    Card(Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 6.dp),
        colors = CardDefaults.cardColors(containerColor = CardBg), shape = RoundedCornerShape(16.dp)) {
        Column(Modifier.padding(14.dp)) {
            Text(title.uppercase(), color = Dim, fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.height(8.dp))
            content()
        }
    }
}

fun fmtTime(epochS: Double): String {
    val d = Date((epochS * 1000).toLong())
    val today = SimpleDateFormat("yyyyMMdd", Locale.US).format(Date())
    val t = SimpleDateFormat("h:mm a", Locale.getDefault()).format(d)
    return if (SimpleDateFormat("yyyyMMdd", Locale.US).format(d) == today) t else "tomorrow $t"
}

fun fmtLeft(seconds: Double): String {
    val s = maxOf(0, seconds.toInt())
    return when {
        s >= 3600 -> "${s / 3600}h ${(s % 3600) / 60}m"
        s >= 60 -> "${s / 60}m ${s % 60}s"
        else -> "${s}s"
    }
}

// ---------------------------------------------------------------- Lights: remote + status
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun LightsScreen(prefs: Prefs) {
    val ctx = LocalContext.current
    val api = remember(prefs.server) { Api(prefs.server) }
    val scope = rememberCoroutineScope()
    var status by remember { mutableStateOf("Connecting…") }
    var nowPlaying by remember { mutableStateOf<JSONObject?>(null) }
    var next by remember { mutableStateOf<JSONObject?>(null) }
    var weather by remember { mutableStateOf<JSONObject?>(null) }
    var themes by remember { mutableStateOf(listOf<String>()) }
    var message by remember { mutableStateOf("") }
    var tick by remember { mutableIntStateOf(0) }

    LaunchedEffect(api) {
        while (isActive) {
            runCatching {
                val ping = api.get("/ping")
                status = "Connected · PrismLume v${ping.optString("version")}"
                nowPlaying = api.get("/api/party/now")
                next = api.get("/api/next")
                if (themes.isEmpty()) themes = api.get("/api/party/themes").keys().asSequence().toList().sorted()
                if (tick % 6 == 0) weather = runCatching { api.get("/api/weather", 10000) }.getOrNull()
            }.onFailure { status = it.message ?: "Can't reach PrismLume" }
            tick++
            delay(5000)
        }
    }
    fun act(label: String, block: suspend () -> Unit) = scope.launch {
        message = runCatching { block(); "✓ $label" }.getOrElse { "⚠ ${it.message}" }
        runCatching { nowPlaying = api.get("/api/party/now") }
    }

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        if (Updater.available) Section("Update") {
            Text("PrismLume app ${Updater.latest} is out (you have ${Updater.installed(ctx)}).", color = Color.White)
            Spacer(Modifier.height(8.dp))
            UpdateButtons()
        }
        LiveView(api)
        Section("Status") {
            Text(status, color = Color.White, fontSize = 14.sp)
            if (SongPlayer.playing || SongPlayer.syncing) {
                Spacer(Modifier.height(6.dp))
                Text("🎶 ${SongPlayer.title} · ${SongPlayer.message}", color = Color(0xFF2AD3B9), fontSize = 15.sp)
            }
            val np = nowPlaying
            if (np != null && !np.isNull("effect")) {
                Spacer(Modifier.height(6.dp))
                Text("▶ ${np.optString("theme")} · ${np.optString("effect")} · ${fmtLeft(np.optDouble("remaining"))} left",
                    color = Color(0xFFFFD59A), fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
            }
            next?.let { n ->
                val now = n.optDouble("now")
                n.optJSONObject("next_on")?.let {
                    Text("🌇 On ${fmtTime(it.getDouble("at"))} · in ${fmtLeft(it.getDouble("at") - now)}", color = Color.White)
                }
                n.optJSONObject("next_off")?.let {
                    Text("🌙 Off ${fmtTime(it.getDouble("at"))} · in ${fmtLeft(it.getDouble("at") - now)}", color = Color.White)
                }
            }
            weather?.let { w ->
                val alert = w.optJSONObject("alert")
                Text("${w.optString("icon")} ${w.optInt("temp")}°${w.optString("unit")} · ${w.optString("text")}" +
                    (alert?.let { " · 🌧️ ${it.optInt("prob")}% ${fmtTime(it.optDouble("at"))}" } ?: ""), color = Color.White)
            }
        }
        Section("Shows") {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                for (t in themes) {
                    Button(onClick = { act("$t started") { api.post("/api/party/start", JSONObject().put("theme", t)) } },
                        shape = RoundedCornerShape(12.dp)) { Text(themeLabel(t)) }
                }
            }
        }
        Section("Quick") {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = { SongPlayer.stop(ctx, tellServer = false); act("Stopped") {
                    api.post("/api/party/stop"); api.post("/api/effect/stop"); api.post("/api/music/song/stop")
                } }) { Text("⏹ Stop") }
                val resume = nowPlaying?.takeIf { it.has("resume") && !it.isNull("resume") }?.optString("resume")
                if (resume != null) {
                    Button(onClick = { act("Resumed $resume") { api.post("/api/resume") } },
                        shape = RoundedCornerShape(12.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF2AD3B9))) {
                        Text("▶ Resume $resume", color = Color(0xFF071018), fontWeight = FontWeight.Bold)
                    }
                }
                OutlinedButton(onClick = { act("All on") { api.post("/api/lan/all", JSONObject().put("on", true)) } }) { Text("💡 All on") }
                OutlinedButton(onClick = { act("All off") {
                    api.post("/api/party/stop"); api.post("/api/effect/stop"); api.post("/api/lan/all", JSONObject().put("on", false))
                } }) { Text("⚫ All off") }
                OutlinedButton(onClick = { act("Music Sync on the PC") {
                    val bulbs = api.get("/api/layout").getJSONArray("bulbs").objects()
                    val ips = JSONArray(bulbs.map { it.getString("ip") })
                    api.post("/api/effect/start", JSONObject().put("ips", ips).put("effect", "musicsync").put("step_ms", 400))
                } }) { Text("🎵 PC music") }
            }
        }
        if (message.isNotEmpty()) Text(message, color = Dim, modifier = Modifier.padding(16.dp, 4.dp))
        Spacer(Modifier.height(12.dp))
    }
}

/** ⬆ Update (downloads, checks and opens the installer) or Check for updates. */
@Composable
fun UpdateButtons() {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    if (Updater.busy) {
        LinearProgressIndicator(progress = { Updater.progress }, modifier = Modifier.fillMaxWidth())
        Text(Updater.message, color = Dim, fontSize = 13.sp, modifier = Modifier.padding(top = 4.dp))
    } else if (Updater.available) {
        Button(onClick = { scope.launch { Updater.install(ctx) } }, shape = RoundedCornerShape(12.dp),
            colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF2AD3B9))) {
            Text("⬆ Update to ${Updater.latest}", color = Color(0xFF071018), fontWeight = FontWeight.Bold)
        }
    } else {
        OutlinedButton(onClick = { scope.launch { Updater.check(ctx) } }) { Text("Check for updates") }
    }
}

/** One bulb as the live view draws it: where it sits (0..1) and what it shows right now. */
data class LiveBulb(val x: Float, val y: Float, val color: Color, val lit: Boolean, val online: Boolean)

/**
 * The house as PrismLume sees it: every bulb at its spot on your layout, glowing in the colour it
 * is showing right now. Refreshes about 8 times a second while the Lights tab is open.
 */
@Composable
fun LiveView(api: Api) {
    var bulbs by remember { mutableStateOf(listOf<LiveBulb>()) }
    LaunchedEffect(api) {
        while (isActive) {
            runCatching {
                bulbs = api.get("/api/live", 3000).getJSONArray("bulbs").objects().map { b ->
                    val rgb = b.getJSONArray("rgb")
                    val r = rgb.getInt(0); val g = rgb.getInt(1); val bl = rgb.getInt(2)
                    LiveBulb(b.optDouble("x").toFloat(), b.optDouble("y").toFloat(), Color(r, g, bl),
                        b.optBoolean("on") && maxOf(r, g, bl) > 8, b.optBoolean("online", true))
                }
            }
            delay(110)          // ~8 times a second: fast enough to catch a 0.1 s bang
        }
    }
    if (bulbs.isEmpty()) return
    Section("Live") {
        val xs = bulbs.map { it.x }; val ys = bulbs.map { it.y }
        val minX = xs.min(); val maxX = xs.max(); val minY = ys.min(); val maxY = ys.max()
        val spanX = maxOf(maxX - minX, 0.001f); val spanY = maxOf(maxY - minY, 0.001f)
        androidx.compose.foundation.Canvas(Modifier.fillMaxWidth().height(130.dp)
            .background(Color(0xFF05070F), RoundedCornerShape(12.dp))) {
            val pad = 22.dp.toPx()
            val w = size.width - 2 * pad; val h = size.height - 2 * pad
            // keep the house's shape: same scale both ways, centred
            val s = minOf(w / spanX, if (spanY < 0.01f) Float.MAX_VALUE else h / spanY)
            val ox = pad + (w - spanX * s) / 2; val oy = pad + (h - spanY * s) / 2
            val radius = minOf(14.dp.toPx(), w / bulbs.size * 0.45f)
            for (b in bulbs) {
                val c = androidx.compose.ui.geometry.Offset(ox + (b.x - minX) * s,
                    if (spanY < 0.01f) size.height / 2 else oy + (b.y - minY) * s)
                if (b.lit) {
                    drawCircle(Brush.radialGradient(listOf(b.color.copy(alpha = 0.55f), Color.Transparent),
                        center = c, radius = radius * 2.6f), radius * 2.6f, c)
                    drawCircle(b.color, radius, c)
                    drawCircle(Color.White.copy(alpha = 0.35f), radius * 0.35f, c)
                } else {
                    drawCircle(Color(0xFF1A2040), radius, c)
                }
                if (!b.online) drawCircle(Color(0xFFFF5A5A), radius * 0.3f,
                    androidx.compose.ui.geometry.Offset(c.x + radius * 0.8f, c.y - radius * 0.8f))
            }
        }
    }
}

fun themeLabel(t: String) = when (t) {
    "christmas" -> "🎄 Christmas"; "neon nights" -> "🌃 Neon Nights"; "cosmic" -> "🌌 Cosmic"
    "snow" -> "❄️ Snow"; "snakes" -> "🐍 Snakes"; "show" -> "🎆 Show"; "random" -> "🎉 Random"
    else -> "✨ " + t.replaceFirstChar { it.uppercase() }
}

// ---------------------------------------------------------------- Song: pick, analyse, play in sync
@Composable
fun SongScreen(prefs: Prefs) {
    val ctx = LocalContext.current
    val sp = SongPlayer
    var nudge by remember { mutableFloatStateOf(prefs.syncNudgeMs.toFloat()) }

    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { picked ->
        if (picked != null) sp.pick(ctx, picked)
    }
    var pcShows by remember { mutableStateOf(listOf<JSONObject>()) }
    LaunchedEffect(prefs.server) {
        pcShows = runCatching { Api(prefs.server).getArray("/api/sequences").objects() }.getOrDefault(emptyList())
            .filter { it.optBoolean("audio") }
    }
    // the show PrismLume can bring back (when nothing is playing), checked every few seconds
    var resume by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(prefs.server) {
        while (isActive) {
            resume = runCatching { Api(prefs.server).get("/api/party/now") }.getOrNull()
                ?.takeIf { it.has("resume") && !it.isNull("resume") }?.optString("resume")
            delay(4000)
        }
    }

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        val r = resume
        if (r != null && !sp.playing && !sp.syncing) {
            Row(Modifier.padding(horizontal = 14.dp, vertical = 6.dp)) {
                Button(onClick = {
                    scope.launch { runCatching { Api(prefs.server).post("/api/resume") }; resume = null }
                }, shape = RoundedCornerShape(12.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF2AD3B9))) {
                    Text("▶ Resume $r", color = Color(0xFF071018), fontWeight = FontWeight.Bold)
                }
            }
        }
        if (pcShows.isNotEmpty()) Section("Song shows on your PC") {
            Text("Made note by note for the song. The song plays from this phone, streamed from PrismLume.",
                color = Dim, fontSize = 13.sp)
            for (s in pcShows) {
                val name = s.getString("name")
                val active = sp.showName == name && (sp.playing || sp.syncing)
                Spacer(Modifier.height(10.dp))
                Text("🎻 ${s.optString("title")}", color = Color.White, fontSize = 17.sp, fontWeight = FontWeight.SemiBold)
                Text("${fmtLeft(s.optDouble("duration"))} · ${s.optInt("notes")} notes · ~${s.optDouble("bpm").toInt()} BPM",
                    color = Dim)
                Spacer(Modifier.height(6.dp))
                if (!active) {
                    Button(onClick = { sp.playShow(ctx, prefs, name, s.optString("title"), s.optDouble("duration")) },
                        enabled = !sp.syncing, shape = RoundedCornerShape(12.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF2AD3B9))) {
                        Text("▶ Play with lights", color = Color(0xFF071018), fontWeight = FontWeight.Bold)
                    }
                } else {
                    LinearProgressIndicator(progress = { sp.played }, modifier = Modifier.fillMaxWidth())
                    Spacer(Modifier.height(8.dp))
                    OutlinedButton(onClick = { sp.stop(ctx) }) { Text("⏹ Stop") }
                }
            }
            if (sp.showName.isNotEmpty() && sp.message.isNotEmpty())
                Text(sp.message, color = Dim, modifier = Modifier.padding(top = 8.dp))
        }
        Section("Play a song with the lights") {
            Text("Pick a song on this phone. PrismLume works out its beats, then the phone plays it out loud " +
                "while the lights hit every beat. It keeps playing if you switch tabs or turn the screen off.",
                color = Dim, fontSize = 13.sp)
            Spacer(Modifier.height(10.dp))
            Button(onClick = { pick.launch(arrayOf("audio/*")) }, enabled = !sp.analysing && !sp.playing && !sp.syncing,
                shape = RoundedCornerShape(12.dp)) { Text("🎶 Pick a song") }
            if (sp.analysing) {
                Spacer(Modifier.height(10.dp))
                Text("Finding the beats in ${sp.title}…", color = Color.White)
                LinearProgressIndicator(progress = { sp.progress }, modifier = Modifier.fillMaxWidth().padding(top = 6.dp))
            }
            sp.map?.let { m ->
                Spacer(Modifier.height(10.dp))
                Text(sp.title, color = Color.White, fontSize = 17.sp, fontWeight = FontWeight.SemiBold)
                Text("${fmtLeft(m.durationS)} · ${m.beats.size} beats · ~${BeatAnalyzer.bpm(m)} BPM", color = Dim)
                Spacer(Modifier.height(10.dp))
                if (!sp.playing && !sp.syncing) {
                    Button(onClick = { sp.play(ctx, prefs) }, shape = RoundedCornerShape(12.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF2AD3B9))) {
                        Text("▶ Play with lights", color = Color(0xFF071018), fontWeight = FontWeight.Bold)
                    }
                } else {
                    LinearProgressIndicator(progress = { sp.played }, modifier = Modifier.fillMaxWidth())
                    Spacer(Modifier.height(8.dp))
                    OutlinedButton(onClick = { sp.stop(ctx) }) { Text("⏹ Stop") }
                }
            }
            if (sp.showName.isEmpty() && sp.message.isNotEmpty())
                Text(sp.message, color = Dim, modifier = Modifier.padding(top = 8.dp))
        }
        Section("Sync") {
            Text("Lights a little early? A Bluetooth speaker or FM radio adds delay — slide right until " +
                "they land on the beat.", color = Dim, fontSize = 13.sp)
            Text("Lights wait ${nudge.toInt()} ms", color = Color.White)
            Slider(value = nudge, onValueChange = { nudge = it }, valueRange = 0f..800f,
                onValueChangeFinished = { prefs.syncNudgeMs = nudge.toInt() })
        }
    }
}

// ---------------------------------------------------------------- Settings: connect, PIN, alerts
@Composable
fun SettingsScreen(prefs: Prefs, onConnected: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var server by remember { mutableStateOf(prefs.server) }
    var pin by remember { mutableStateOf("") }
    var message by remember { mutableStateOf("") }
    val toggles = remember { AlertKind.entries.associateWith { mutableStateOf(prefs.notifyOn(it.key)) } }

    fun connect(addr: String) {
        prefs.server = addr
        server = prefs.server
        scope.launch {
            message = runCatching {
                val v = Api(prefs.server).get("/ping").optString("version")
                prefs.lastEventId = -1L                         // start alerts from now
                Notify.check(ctx)
                onConnected()
                "✓ Connected to PrismLume v$v"
            }.getOrElse { "⚠ ${it.message}" }
        }
    }
    val scan = rememberLauncherForActivityResult(ScanContract()) { r -> r.contents?.let { connect(it) } }

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        Section("Connect to PrismLume") {
            Text("On the PC, open PrismLume → ⚙️ Settings and scan the QR code — or type the address.",
                color = Dim, fontSize = 13.sp)
            Spacer(Modifier.height(8.dp))
            Button(onClick = {
                scan.launch(ScanOptions().setDesiredBarcodeFormats(ScanOptions.QR_CODE)
                    .setPrompt("Scan the QR code in PrismLume → ⚙️ Settings").setBeepEnabled(false))
            }, shape = RoundedCornerShape(12.dp)) { Text("📷 Scan QR code") }
            Spacer(Modifier.height(8.dp))
            OutlinedTextField(value = server, onValueChange = { server = it }, singleLine = true,
                label = { Text("Address, e.g. 192.168.1.8:8815") }, modifier = Modifier.fillMaxWidth(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri))
            Spacer(Modifier.height(8.dp))
            OutlinedButton(onClick = { connect(server) }) { Text("Connect") }
            if (message.isNotEmpty()) Text(message, color = Color.White, modifier = Modifier.padding(top = 8.dp))
        }
        Section("PIN (only if you set one)") {
            Row(verticalAlignment = Alignment.CenterVertically) {
                OutlinedTextField(value = pin, onValueChange = { pin = it }, singleLine = true, label = { Text("PIN") },
                    visualTransformation = PasswordVisualTransformation(), modifier = Modifier.weight(1f),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword))
                Spacer(Modifier.width(8.dp))
                OutlinedButton(onClick = { scope.launch {
                    message = runCatching { Api(prefs.server).post("/api/auth/login", JSONObject().put("pin", pin)); "✓ Unlocked" }
                        .getOrElse { "⚠ ${it.message}" }
                } }) { Text("Unlock") }
            }
        }
        Section("Notifications") {
            for (k in AlertKind.entries) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text(k.label, color = Color.White, modifier = Modifier.weight(1f))
                    Switch(checked = toggles[k]!!.value, onCheckedChange = {
                        toggles[k]!!.value = it; prefs.setNotify(k.key, it)
                    })
                }
            }
            Text("Checked every 15 minutes in the background (Android's limit), and every time you open the app. " +
                "Works on your home Wi-Fi, or anywhere with Tailscale.", color = Dim, fontSize = 12.sp)
            Spacer(Modifier.height(6.dp))
            OutlinedButton(onClick = { scope.launch {
                message = runCatching { "✓ Checked — ${Notify.check(ctx)} new" }.getOrElse { "⚠ ${it.message}" }
            } }) { Text("Check now") }
        }
        Section("App update") {
            Text("This app: version ${Updater.installed(ctx)}", color = Color.White)
            if (Updater.message.isNotEmpty()) Text(Updater.message, color = Dim, fontSize = 13.sp)
            Spacer(Modifier.height(8.dp))
            UpdateButtons()
        }
        Text("PrismLume companion ${appVersion(ctx)}", color = Dim, fontSize = 12.sp, modifier = Modifier.padding(16.dp))
    }
}

fun appVersion(ctx: android.content.Context): String =
    runCatching { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName ?: "" }.getOrDefault("")
