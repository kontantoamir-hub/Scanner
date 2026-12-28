package com.scanner.dashboard

import android.content.Context
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextDirection
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import kotlin.math.sqrt

// ---------------- ثوابت مطابقة لـ scanner.py ----------------
const val FEE_PCT = 0.2          // TRADING_FEE_PCT
const val BREAKEVEN_BAND = 0.1   // BREAKEVEN_BAND_PCT
const val ACTIVE_FILE = "closed_trades.json"
const val OPEN_FILE = "open_positions.json"
const val CHAIN_FILE = "archive_gists_chain.json"
const val ARCHIVE_PREFIX = "closed_trades_archive_"
const val REPORTS_FILE = "app_reports.json"
const val SHADOW_OPEN_FILE = "shadow_positions.json"      // صفقات رسمية-2/مبكرة-2 الظلية المفتوحة
const val SHADOW_CLOSED_FILE = "shadow_closed_trades.json"  // مغلقات النسختين الظليتين

// ---------------- التحديث التلقائي ----------------
const val REFRESH_SECONDS = 15                 // الصفقات المفتوحة + الأسعار + التقارير (طلبات شرطية ETag: خفيفة)
const val ARCHIVE_REFRESH_MS = 5 * 60 * 1000L  // إعادة فحص الأرشيف الكامل
const val PULL_INDICATOR_MS = 2000L            // مدة بقاء دائرة السحب للتحديث

val TYPE_ORDER = listOf("official", "early", "breakout", "experimental", "official_v2", "early_v2")

// النوعان المجمّدان بقرار 28 ديسمبر 2026: لا صفقات جديدة ولا تنبيهات
fun typeFrozen(k: String): Boolean = k == "official" || k == "early"

// ---------------- اللغة (ar / fr / en) ----------------
object Lang {
    var cur by mutableStateOf("ar")
}

// يختار النص حسب اللغة الحالية؛ قراءة Lang.cur داخل Composable تعيد رسم الواجهة عند تغيير اللغة
fun t(ar: String, fr: String, en: String): String = when (Lang.cur) {
    "fr" -> fr
    "en" -> en
    else -> ar
}

// أسباب الإغلاق التي يكتبها البوت اليوم (scanner.py / paper_trading.py)
fun reasonLabel(k: String): String = when (k) {
    "SL" -> t("وقف الخسارة", "Stop loss", "Stop loss")
    "SL_TRAIL" -> t("خروج التتبّع", "Sortie trailing", "Trailing exit")
    "TP1" -> t("الهدف الأول", "Objectif 1", "Target 1")
    "TP2" -> t("الهدف الممتد", "Objectif 2", "Target 2")
    "BE_EXIT" -> t("خروج عند التعادل", "Sortie à l'équilibre", "Breakeven exit")
    "PROFIT_LOCK_EXIT" -> t("قفل ربح", "Profit verrouillé", "Profit locked")
    "REGIME_EXIT" -> t("خروج احترازي — انقلاب السوق", "Sortie — retournement marché", "Exit — regime flip")
    "REVERSAL_EXIT" -> t("خروج مبكر — انعكاس العملة", "Sortie — retournement du coin", "Exit — coin reversal")
    "EXPIRED" -> t("انتهاء المدة", "Expiration", "Time stop")
    else -> k
}

fun typeLabel(k: String): String = when (k) {
    "official" -> t("رسمية", "Officielle", "Official")
    "early" -> t("مبكرة", "Précoce", "Early")
    "breakout" -> t("انفجار", "Explosion", "Breakout")
    "experimental" -> t("تجريبية", "Expérimentale", "Experimental")
    "official_v2" -> t("رسمية-2", "Officielle-2", "Official-2")
    "early_v2" -> t("مبكرة-2", "Précoce-2", "Early-2")
    else -> k
}

// ترتيب الخانات: الأداء ثم الصفقات ثم التقارير ثم المحفظة ثم المحاكي
fun tabLabels(): List<String> = listOf(
    t("الأداء", "Performance", "Performance"),
    t("الصفقات", "Trades", "Trades"),
    t("التقارير", "Rapports", "Reports"),
    t("المحفظة", "Portefeuille", "Portfolio"),
    t("المحاكي", "Simulateur", "Simulator")
)

// نوع الأيقونة لكل خانة (NavIcon: 0=صفقات 1=أداء 2=تقارير 3=محاكي 4=محفظة)
val TAB_ICONS = listOf(1, 0, 2, 4, 3)

// يُحدَّث من MainActivity: لا نستهلك الشبكة والتطبيق في الخلفية
object Fg {
    var on by mutableStateOf(true)
}

// ---------------- النماذج ----------------
data class OpenPos(
    val symbol: String, val type: String, val entry: Double,
    val sl: Double, val tp1: Double, val openedAt: String,
    // حقول إدارة الصفقة كما يخزّنها البوت اليوم (تعادل / جزئي / تتبع)
    val beDone: Boolean = false,
    val partialDone: Boolean = false,
    val trailActive: Boolean = false,
    val maxHigh: Double = Double.NaN
)

data class Trade(
    val symbol: String, val type: String, val entry: Double,
    val exit: Double, val reason: String, val closedAt: String,
    val partialDone: Boolean = false,
    val partialExit: Double = Double.NaN,
    val partialRatio: Double = 0.5
) {
    // نفس حساب pnl.py: دمج الإغلاق الجزئي (إن وُجد) ثم خصم العمولة
    val net: Double?
        get() {
            if (!(entry > 0 && exit > 0)) return null
            var gross = (exit - entry) / entry * 100.0
            if (partialDone) {
                // نفس صرامة pnl.py: جزئي بلا سعر صالح، أو نسبة خارج (0,1) = لا رقم
                if (partialExit.isNaN() || partialExit <= 0) return null
                if (!(partialRatio > 0.0 && partialRatio < 1.0)) return null
                gross = partialRatio * ((partialExit - entry) / entry * 100.0) +
                    (1 - partialRatio) * gross
            }
            return gross - FEE_PCT
        }
}

data class Summary(
    val n: Int, val wins: Int, val losses: Int, val flat: Int,
    val avg: Double, val avgWin: Double, val avgLoss: Double,
    val pf: Double, val ciLow: Double, val ciHigh: Double
)

// ---- أقسام app_reports.json ----
data class SectionInfo(val ok: Boolean, val stale: Boolean, val error: String, val updatedAt: String)

data class TextSection(val info: SectionInfo, val messages: List<String>, val notes: List<String>)

data class TypeSim(val type: String, val count: Int, val profit: Double, val wins: Int, val losses: Int)

data class Preset(
    val key: String, val label: String, val text: String,
    val n: Int, val wins: Int, val losses: Int, val skipped: Int,
    val capital: Double, val finalBalance: Double, val totalProfit: Double,
    val maxConcurrent: Int, val byType: List<TypeSim>
)

data class SimSection(val info: SectionInfo, val presets: List<Preset>)

data class PaperRow(
    val key: String, val label: String, val n: Int, val wr: Double, val mean: Double,
    val totalUsd: Double, val cap: Double
)

data class PaperSection(
    val info: SectionInfo, val messages: List<String>, val rows: List<PaperRow>,
    val available: Double, val initial: Double, val realized: Double, val openCount: Int
)

data class MarketNow(val info: SectionInfo, val regime: String, val interval: String)

data class Reports(
    val generatedAt: String,
    val tradeStats: TextSection?,
    val regime: TextSection?,
    val sim: SimSection?,
    val paper: PaperSection?,
    val market: MarketNow?
)

data class Snapshot(
    val open: List<OpenPos>,
    val shadowOpen: List<OpenPos>,
    val shadowClosed: List<Trade>,
    val prices: Map<String, Double>,
    val trades: List<Trade>,
    val activeCount: Int,
    val archiveCount: Int,
    val archiveFiles: Int,
    val gists: Int,
    val reports: Reports?,
    val reportsError: String,
    val loadedAt: Long
)

// ---------------- التحليل الإحصائي ----------------
fun summarize(list: List<Trade>): Summary {
    val v = list.mapNotNull { it.net }
    val n = v.size
    if (n == 0) return Summary(0, 0, 0, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    val w = v.filter { it > BREAKEVEN_BAND }
    val l = v.filter { it < -BREAKEVEN_BAND }
    val avg = v.average()
    val sd = if (n > 1) sqrt(v.sumOf { (it - avg) * (it - avg) } / (n - 1)) else 0.0
    val half = if (n > 1) 1.96 * sd / sqrt(n.toDouble()) else 0.0
    val pos = v.filter { it > 0 }.sum()
    val neg = -v.filter { it < 0 }.sum()
    val pf = if (neg > 0) pos / neg else if (pos > 0) Double.POSITIVE_INFINITY else 0.0
    return Summary(
        n, w.size, l.size, n - w.size - l.size, avg,
        if (w.isEmpty()) 0.0 else w.average(),
        if (l.isEmpty()) 0.0 else l.average(),
        pf, avg - half, avg + half
    )
}

// ---------------- قراءة Gist (الأرشيف الكامل بنفس تنظيم scanner.py) ----------------
object Repo {
    private class Cached(val etag: String, val body: String)

    private val cache = HashMap<String, Cached>()
    private val tradeMemo = HashMap<String, Pair<String, List<Trade>>>()

    private var cfgKey = ""
    private var archiveReady = false
    private var archiveKey = ""
    private var archiveAt = 0L
    private var archiveTrades: List<Trade> = emptyList()
    private var archiveFileCount = 0
    private var archiveGistCount = 0
    private var lastPrices: Map<String, Double> = emptyMap()
    private var repRaw = ""
    private var repParsed: Reports? = null
    private var repError = ""

    // طلب مع ETag: الاستجابة 304 لا تحمّل البيانات ولا تُحسب من حد GitHub API
    private fun http(url: String, token: String?, cacheable: Boolean = true): String {
        val c = URL(url).openConnection() as HttpURLConnection
        try {
            c.connectTimeout = 20000
            c.readTimeout = 30000
            c.setRequestProperty("User-Agent", "MarketScannerApp")
            if (url.contains("api.github.com")) c.setRequestProperty("Accept", "application/vnd.github+json")
            if (token != null) c.setRequestProperty("Authorization", "token $token")
            val cached = if (cacheable) synchronized(cache) { cache[url] } else null
            if (cached != null) c.setRequestProperty("If-None-Match", cached.etag)
            val code = c.responseCode
            if (code == 304 && cached != null) return cached.body
            if (code !in 200..299) {
                val hint = when (code) {
                    401 -> t(" (التوكن غير صالح)", " (jeton invalide)", " (invalid token)")
                    403, 429 -> t(
                        " (حد الطلبات أو صلاحيات ناقصة)",
                        " (limite de requêtes ou droits insuffisants)",
                        " (rate limit or missing permissions)"
                    )
                    404 -> t(
                        " (المعرّف خاطئ أو لا توجد صلاحية)",
                        " (identifiant erroné ou accès refusé)",
                        " (wrong ID or no access)"
                    )
                    else -> ""
                }
                throw Exception("HTTP $code$hint — ${URL(url).host}")
            }
            val body = c.inputStream.bufferedReader().use { it.readText() }
            val etag = c.getHeaderField("ETag")
            if (cacheable && etag != null) synchronized(cache) { cache[url] = Cached(etag, body) }
            return body
        } finally {
            c.disconnect()
        }
    }

    private fun gistFiles(id: String, token: String): JSONObject =
        JSONObject(http("https://api.github.com/gists/$id", token)).getJSONObject("files")

    // الملفات الكبيرة قد يقطعها GitHub API (truncated) → نجلبها كاملة من raw_url
    private fun content(f: JSONObject): String =
        if (f.optBoolean("truncated")) http(f.getString("raw_url"), null)
        else f.optString("content")

    private fun parseTrades(raw: String): List<Trade> {
        if (raw.isBlank()) return emptyList()
        val a = JSONArray(raw)
        return (0 until a.length()).map { i ->
            val o = a.getJSONObject(i)
            Trade(
                o.optString("symbol"),
                o.optString("type", "official").ifBlank { "official" },
                o.optDouble("entry", Double.NaN),
                o.optDouble("exit_price", Double.NaN),
                o.optString("closed_reason", "UNKNOWN"),
                o.optString("closed_at"),
                o.optBoolean("partial_done", false),
                o.optDouble("partial_exit_price", Double.NaN),
                o.optDouble("partial_ratio", 0.5)
            )
        }
    }

    // نفس النص = نفس النتيجة، فلا نعيد التحليل عند 304
    private fun parseTradesMemo(key: String, raw: String): List<Trade> {
        val m = tradeMemo[key]
        if (m != null && m.first == raw) return m.second
        val t = parseTrades(raw)
        tradeMemo[key] = Pair(raw, t)
        return t
    }

    private fun parseOpen(raw: String): List<OpenPos> {
        if (raw.isBlank()) return emptyList()
        val a = JSONArray(raw)
        return (0 until a.length()).map { i ->
            val o = a.getJSONObject(i)
            OpenPos(
                o.optString("symbol"),
                o.optString("type", "official").ifBlank { "official" },
                o.optDouble("entry", Double.NaN),
                o.optDouble("sl", Double.NaN),
                o.optJSONArray("tps")?.optDouble(0, Double.NaN) ?: Double.NaN,
                o.optString("opened_at"),
                o.optBoolean("be_done", false),
                o.optBoolean("partial_done", false),
                o.optBoolean("trail_activated", false),
                o.optDouble("max_high", Double.NaN)
            )
        }
    }

    // ---- app_reports.json ----
    private fun infoOf(o: JSONObject) = SectionInfo(
        o.optBoolean("ok", false), o.optBoolean("stale", false),
        o.optString("error", ""), o.optString("updated_at", "")
    )

    private fun textList(o: JSONObject, key: String): List<String> {
        val v = o.opt(key)
        if (v is JSONArray) {
            val out = ArrayList<String>()
            for (i in 0 until v.length()) {
                val s = v.optString(i, "")
                if (s.isNotBlank()) out.add(s)
            }
            return out
        }
        if (v is String && v.isNotBlank()) return listOf(v)
        return emptyList()
    }

    private fun textSection(o: JSONObject?): TextSection? {
        if (o == null) return null
        return TextSection(infoOf(o), textList(o, "messages"), textList(o, "notes"))
    }

    private fun simSection(o: JSONObject?): SimSection? {
        if (o == null) return null
        val list = ArrayList<Preset>()
        val arr = o.optJSONArray("presets")
        if (arr != null) {
            for (i in 0 until arr.length()) {
                val p = arr.optJSONObject(i) ?: continue
                val r = p.optJSONObject("res") ?: JSONObject()
                val types = ArrayList<TypeSim>()
                val bt = r.optJSONObject("by_type")
                if (bt != null) {
                    val ks = bt.keys()
                    while (ks.hasNext()) {
                        val k = ks.next()
                        val v = bt.optJSONObject(k) ?: continue
                        types.add(
                            TypeSim(k, v.optInt("count"), v.optDouble("profit", 0.0), v.optInt("wins"), v.optInt("losses"))
                        )
                    }
                }
                list.add(
                    Preset(
                        p.optString("key"), p.optString("label"), p.optString("text"),
                        r.optInt("n"), r.optInt("wins"), r.optInt("losses"), r.optInt("skipped"),
                        r.optDouble("capital", 0.0), r.optDouble("final_balance", 0.0),
                        r.optDouble("total_profit", 0.0), r.optInt("max_concurrent"), types
                    )
                )
            }
        }
        return SimSection(infoOf(o), list)
    }

    private fun paperSection(o: JSONObject?): PaperSection? {
        if (o == null) return null
        val rows = ArrayList<PaperRow>()
        val arr = o.optJSONArray("compare")
        if (arr != null) {
            for (i in 0 until arr.length()) {
                val r = arr.optJSONObject(i) ?: continue
                rows.add(
                    PaperRow(
                        r.optString("key"), r.optString("label"), r.optInt("n"), r.optDouble("wr", 0.0),
                        r.optDouble("mean", 0.0), r.optDouble("total_usd", 0.0), r.optDouble("cap", 0.0)
                    )
                )
            }
        }
        val b = o.optJSONObject("balance") ?: JSONObject()
        return PaperSection(
            infoOf(o), textList(o, "messages"), rows,
            b.optDouble("available", 0.0), b.optDouble("initial_capital", 0.0),
            b.optDouble("realized_pnl_usd", 0.0), b.optInt("open_count")
        )
    }

    private fun marketSection(o: JSONObject?): MarketNow? {
        if (o == null) return null
        return MarketNow(infoOf(o), o.optString("regime", "unknown"), o.optString("interval", ""))
    }

    private fun parseReports(raw: String): Reports {
        val root = JSONObject(raw)
        val secs = root.optJSONObject("sections") ?: JSONObject()
        return Reports(
            root.optString("generated_at", ""),
            textSection(secs.optJSONObject("trade_stats")),
            textSection(secs.optJSONObject("market_regime")),
            simSection(secs.optJSONObject("simulator")),
            paperSection(secs.optJSONObject("paper")),
            marketSection(secs.optJSONObject("market_now"))
        )
    }

    // الأرشيف الكامل: كل Gists السلسلة + الـGist الرئيسي (قد يحوي ملفات أرشيف بنفسه).
    // أي فشل بجلب أي Gist يوقف التحميل بدل عرض بيانات ناقصة بصمت (والنسخة السابقة تبقى كما هي).
    private fun loadArchive(gistId: String, token: String, main: JSONObject, chainRaw: String) {
        val chain: List<String> =
            if (chainRaw.isBlank()) emptyList()
            else JSONArray(chainRaw).let { a -> (0 until a.length()).map { a.getString(it) } }
        val ids = (chain + gistId).distinct()
        val archive = ArrayList<Trade>()
        var files = 0
        for (id in ids) {
            val fs = if (id == gistId) main else gistFiles(id, token)
            val names = fs.keys().asSequence().filter { it.startsWith(ARCHIVE_PREFIX) }.sorted().toList()
            for (nm in names) {
                archive.addAll(parseTradesMemo("$id/$nm", content(fs.getJSONObject(nm))))
                files++
            }
        }
        archiveTrades = archive
        archiveFileCount = files
        archiveGistCount = ids.size
    }

    @Synchronized
    fun load(gistId: String, token: String, forceArchive: Boolean): Snapshot {
        val key = "$gistId|$token"
        if (key != cfgKey) {
            cfgKey = key
            synchronized(cache) { cache.clear() }
            tradeMemo.clear()
            archiveReady = false
            archiveKey = ""
            archiveTrades = emptyList()
            lastPrices = emptyMap()
            repRaw = ""
            repParsed = null
            repError = ""
        }

        val main = gistFiles(gistId, token)
        fun txt(name: String): String = main.optJSONObject(name)?.let { content(it) } ?: ""

        val open = parseOpen(txt(OPEN_FILE))
        // القياس الظلي (رسمية-2/مبكرة-2): ملفان منفصلان؛ غيابهما يعني لا صفقات ظلية بعد،
        // وفساد أحدهما لا يعطّل بقية الشاشات — يبقى فارغًا فقط.
        val shadowOpen = try { parseOpen(txt(SHADOW_OPEN_FILE)) } catch (e: Exception) { emptyList() }
        val shadowClosed = try { parseTradesMemo("shadow", txt(SHADOW_CLOSED_FILE)) } catch (e: Exception) { emptyList() }
        val active = parseTradesMemo("active", txt(ACTIVE_FILE))

        val chainRaw = txt(CHAIN_FILE)
        val now = System.currentTimeMillis()
        if (forceArchive || !archiveReady || chainRaw != archiveKey || now - archiveAt > ARCHIVE_REFRESH_MS) {
            loadArchive(gistId, token, main, chainRaw)
            archiveKey = chainRaw
            archiveAt = now
            archiveReady = true
        }
        val all = (archiveTrades + active).sortedBy { it.closedAt }

        // التقارير: فشل قراءتها لا يمنع بقية الشاشات
        val raw = txt(REPORTS_FILE)
        if (raw != repRaw) {
            repRaw = raw
            if (raw.isBlank()) {
                repParsed = null
                repError = t(
                    "الملف $REPORTS_FILE غير موجود في الـ Gist بعد.",
                    "Le fichier $REPORTS_FILE n'existe pas encore dans le Gist.",
                    "$REPORTS_FILE does not exist in the Gist yet."
                )
            } else {
                try {
                    repParsed = parseReports(raw)
                    repError = ""
                } catch (e: Exception) {
                    repParsed = null
                    repError = t(
                        "تعذّر قراءة $REPORTS_FILE: ${e.message}",
                        "Lecture de $REPORTS_FILE impossible : ${e.message}",
                        "Could not read $REPORTS_FILE: ${e.message}"
                    )
                }
            }
        }

        // الأسعار الحالية اختيارية — لو فشلت نعرض آخر أسعار ناجحة
        val syms = (open + shadowOpen).map { it.symbol }.distinct()
        if (syms.isNotEmpty()) {
            try {
                val q = URLEncoder.encode(JSONArray(syms).toString(), "UTF-8")
                val arr = JSONArray(
                    http(
                        "https://data-api.binance.vision/api/v3/ticker/price?symbols=$q",
                        null, false
                    )
                )
                val p = HashMap<String, Double>()
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    p[o.getString("symbol")] = o.getString("price").toDouble()
                }
                lastPrices = p
            } catch (e: Exception) {
                // نبقي آخر أسعار معروفة
            }
        }
        val prices = lastPrices.filterKeys { it in syms }

        return Snapshot(
            open, shadowOpen, shadowClosed, prices, all, active.size, archiveTrades.size,
            archiveFileCount, archiveGistCount, repParsed, repError, now
        )
    }
}

// ---------------- أدوات التنسيق ----------------
fun pct(v: Double): String = String.format(Locale.US, "%+.2f%%", v)
fun num(v: Double): String = if (v.isNaN()) "—" else String.format(Locale.US, "%.6g", v)
fun usd(v: Double): String = String.format(Locale.US, "%+.2f\$", v)
fun usdPlain(v: Double): String = String.format(Locale.US, "%.2f\$", v)
fun pctColor(v: Double): Color = if (v > 0) Pal.Up else if (v < 0) Pal.Down else Color.Unspecified

fun clock(ms: Long): String = SimpleDateFormat("HH:mm:ss", Locale.US).format(Date(ms))

fun localTime(iso: String): String {
    if (iso.isBlank()) return "—"
    return try {
        val p = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US)
        p.timeZone = TimeZone.getTimeZone("UTC")
        val d = p.parse(iso) ?: return iso
        SimpleDateFormat("MM-dd HH:mm", Locale.US).format(d)
    } catch (e: Exception) {
        iso
    }
}

fun isSepLine(l: String): Boolean {
    val s = l.trim()
    return s.isNotEmpty() && s.all { it == '━' || it == '─' || it == '═' || it == '-' || it == '=' || it == '_' || it == '—' }
}

fun cleanBody(m: String): String = m.lines().filterNot { isSepLine(it) }.joinToString("\n").trim()

fun titleOf(m: String): String {
    val l = m.lines().firstOrNull { it.isNotBlank() && !isSepLine(it) } ?: return t("تقرير", "Rapport", "Report")
    val s = l.trim()
    return if (s.length > 70) s.take(70) + "…" else s
}

// ---- نصوص جاهزة للنسخ ----
fun summaryCopy(title: String, s: Summary): String {
    if (s.n == 0) return "$title: " + t("لا توجد صفقات", "aucun trade", "no trades")
    return buildString {
        appendLine(title)
        appendLine(t("عدد الصفقات", "Nombre de trades", "Number of trades") + ": ${s.n}")
        appendLine(t("فوز / خسارة / متعادل", "Gains / Pertes / Neutres", "Wins / Losses / Flat") + ": ${s.wins} / ${s.losses} / ${s.flat}")
        appendLine(t("نسبة النجاح", "Taux de réussite", "Win rate") + ": ${String.format(Locale.US, "%.1f%%", s.wins * 100.0 / s.n)}")
        appendLine(t("متوسط صافي/صفقة", "Net moyen/trade", "Avg net/trade") + ": ${pct(s.avg)}")
        appendLine(t("متوسط الربح", "Gain moyen", "Avg win") + ": ${pct(s.avgWin)}")
        appendLine(t("متوسط الخسارة", "Perte moyenne", "Avg loss") + ": ${pct(s.avgLoss)}")
        appendLine("Profit Factor: ${if (s.pf.isInfinite()) "∞" else String.format(Locale.US, "%.2f", s.pf)}")
        append(t("فاصل 95%", "Intervalle 95 %", "95% interval") + ": ${pct(s.ciLow)} → ${pct(s.ciHigh)}")
    }
}

fun sectionText(sec: TextSection?): String =
    sec?.messages?.joinToString("\n\n") { cleanBody(it) } ?: ""

// تسميات القيم القادمة من التقرير (مفاتيح ثابتة) حسب اللغة الحالية
fun presetLabel(p: Preset): String = when {
    p.key.length > 1 && p.key.startsWith("d") && p.key.drop(1).all { it.isDigit() } -> {
        val d = p.key.drop(1)
        t("$d أيام", "$d jours", "$d days")
    }
    p.key == "since" ->
        if (p.label.contains("Reset")) t("منذ آخر Reset", "Depuis le dernier Reset", "Since last Reset")
        else t("منذ بداية السجل", "Depuis le début du journal", "Since journal start")
    else -> p.label
}

fun paperLabel(r: PaperRow): String = when {
    r.key == "main" -> t("💼 الرئيسية (كل الإشارات)", "💼 Principal (tous les signaux)", "💼 Main (all signals)")
    r.key.startsWith("sub_") -> {
        val ty = typeLabel(r.key.removePrefix("sub_"))
        t("محفظة $ty", "Portefeuille $ty", "$ty portfolio")
    }
    else -> r.label
}

// ---------------- الثيم (Bloomberg-style) ----------------
object Pal {
    val Bg = Color(0xFF0B0D10)
    val Card = Color(0xFF14171B)
    val Line = Color(0xFF23272D)
    val Text = Color(0xFFE6E8EB)
    val Muted = Color(0xFF8A9099)
    val Amber = Color(0xFFFFB000)
    val Up = Color(0xFF2EBD85)
    val Down = Color(0xFFF6465D)
}

val NumStyle = TextStyle(fontFamily = FontFamily.Monospace, textDirection = TextDirection.Ltr)

fun cv(c: Color): Color = if (c == Color.Unspecified) Pal.Text else c

val AppColors = darkColorScheme(
    primary = Pal.Amber,
    onPrimary = Color.Black,
    background = Pal.Bg,
    onBackground = Pal.Text,
    surface = Pal.Bg,
    onSurface = Pal.Text,
    surfaceVariant = Pal.Card,
    onSurfaceVariant = Pal.Muted,
    outline = Pal.Line,
    error = Pal.Down
)

// ---------------- الواجهة ----------------
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // اللغة المحفوظة تُحمَّل قبل أول رسم للواجهة
        Lang.cur = getSharedPreferences("cfg", Context.MODE_PRIVATE).getString("lang", "ar") ?: "ar"
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT)
        )
        setContent {
            MaterialTheme(colorScheme = AppColors) {
                // العربية: من اليمين لليسار — الفرنسية والإنجليزية: من اليسار لليمين
                val dir = if (Lang.cur == "ar") LayoutDirection.Rtl else LayoutDirection.Ltr
                CompositionLocalProvider(LocalLayoutDirection provides dir) {
                    Surface(Modifier.fillMaxSize(), color = Pal.Bg) {
                        Column(Modifier.fillMaxSize().systemBarsPadding()) { App() }
                    }
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        Fg.on = true
    }

    override fun onStop() {
        Fg.on = false
        super.onStop()
    }
}

@Composable
fun App() {
    val ctx = LocalContext.current
    val prefs = remember { ctx.getSharedPreferences("cfg", Context.MODE_PRIVATE) }
    var gistId by remember { mutableStateOf(prefs.getString("gist_id", "") ?: "") }
    var token by remember { mutableStateOf(prefs.getString("token", "") ?: "") }
    var editing by remember { mutableStateOf(gistId.isBlank() || token.isBlank()) }

    val onLang: (String) -> Unit = { code ->
        Lang.cur = code
        prefs.edit().putString("lang", code).apply()
    }

    if (editing) {
        Setup(
            gistId, token,
            canCancel = gistId.isNotBlank() && token.isNotBlank(),
            onCancel = { editing = false },
            onLang = onLang
        ) { g, tk ->
            prefs.edit().putString("gist_id", g.trim()).putString("token", tk.trim()).apply()
            gistId = g.trim()
            token = tk.trim()
            editing = false
        }
    } else {
        Dashboard(gistId, token) { editing = true }
    }
}

@Composable
fun Setup(
    gistId: String, token: String, canCancel: Boolean, onCancel: () -> Unit,
    onLang: (String) -> Unit, onSave: (String, String) -> Unit
) {
    var g by remember { mutableStateOf(gistId) }
    var tk by remember { mutableStateOf(token) }
    val fieldColors = OutlinedTextFieldDefaults.colors(
        focusedBorderColor = Pal.Amber,
        unfocusedBorderColor = Pal.Line,
        focusedLabelColor = Pal.Amber,
        unfocusedLabelColor = Pal.Muted,
        cursorColor = Pal.Amber,
        focusedTextColor = Pal.Text,
        unfocusedTextColor = Pal.Text
    )
    Column(
        Modifier.verticalScroll(rememberScrollState()).padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        Text("MARKET SCANNER", color = Pal.Amber, fontSize = 13.sp, fontWeight = FontWeight.Medium, letterSpacing = 1.5.sp)
        Text(t("الإعدادات", "Réglages", "Settings"), fontSize = 24.sp, fontWeight = FontWeight.Medium)
        Text(
            t(
                "تُحفظ هذه القيم داخل التطبيق على هاتفك فقط.",
                "Ces valeurs sont enregistrées uniquement sur votre téléphone.",
                "These values are stored only on your phone."
            ),
            color = Pal.Muted, fontSize = 13.sp
        )

        // ---- اللغة ----
        Text(t("اللغة", "Langue", "Language"), color = Pal.Amber, fontSize = 13.sp, fontWeight = FontWeight.Medium)
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Seg("العربية", Lang.cur == "ar", Modifier.weight(1f)) { onLang("ar") }
            Seg("Français", Lang.cur == "fr", Modifier.weight(1f)) { onLang("fr") }
            Seg("English", Lang.cur == "en", Modifier.weight(1f)) { onLang("en") }
        }

        OutlinedTextField(
            g, { g = it }, label = { Text("GIST_ID") }, singleLine = true,
            colors = fieldColors, shape = RoundedCornerShape(8.dp), modifier = Modifier.fillMaxWidth()
        )
        OutlinedTextField(
            tk, { tk = it }, label = { Text("GIST_TOKEN") }, singleLine = true,
            visualTransformation = PasswordVisualTransformation(),
            colors = fieldColors, shape = RoundedCornerShape(8.dp), modifier = Modifier.fillMaxWidth()
        )
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Button(
                onClick = { onSave(g, tk) },
                enabled = g.isNotBlank() && tk.isNotBlank(),
                shape = RoundedCornerShape(8.dp),
                colors = ButtonDefaults.buttonColors(
                    containerColor = Pal.Amber, contentColor = Color.Black,
                    disabledContainerColor = Pal.Line, disabledContentColor = Pal.Muted
                )
            ) { Text(t("حفظ", "Enregistrer", "Save"), fontWeight = FontWeight.Medium) }
            if (canCancel) TextButton(onClick = onCancel) {
                Text(t("إلغاء", "Annuler", "Cancel"), color = Pal.Muted)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class, ExperimentalFoundationApi::class)
@Composable
fun Dashboard(gistId: String, token: String, onSettings: () -> Unit) {
    var snap by remember { mutableStateOf<Snapshot?>(null) }
    var err by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(true) }
    var manual by remember { mutableIntStateOf(0) }
    var pulling by remember { mutableStateOf(false) }   // دائرة السحب للتحديث (تختفي بعد ثانيتين)

    val scope = rememberCoroutineScope()
    // الصفحة 0 = الأداء (الخانة الأولى عند فتح التطبيق)
    val pagerState = rememberPagerState(initialPage = 0, pageCount = { TABS_COUNT })

    // حلقة التحديث التلقائي: تتوقف في الخلفية، وتحدّث فوراً عند العودة للتطبيق.
    // إعادة تشغيلها (السحب للتحديث أو تغيير الإعدادات) تفرض إعادة فحص الأرشيف الكامل.
    LaunchedEffect(gistId, token, manual) {
        var since = REFRESH_SECONDS
        var first = true
        while (true) {
            if (Fg.on) {
                if (since >= REFRESH_SECONDS) {
                    since = 0
                    busy = true
                    try {
                        val force = first
                        first = false
                        snap = withContext(Dispatchers.IO) { Repo.load(gistId, token, force) }
                        err = ""
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        err = e.message ?: e.toString()
                    }
                    busy = false
                }
                since++
            } else {
                since = REFRESH_SECONDS
            }
            delay(1000)
        }
    }

    val cur = snap
    val dot = if (err.isNotEmpty()) Pal.Down else if (busy) Pal.Amber else Pal.Up
    Column(Modifier.fillMaxSize()) {
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.size(7.dp).clip(CircleShape).background(dot))
                Spacer(Modifier.width(8.dp))
                Column {
                    Text("MARKET SCANNER", color = Pal.Amber, fontSize = 13.sp, fontWeight = FontWeight.Medium, letterSpacing = 1.5.sp)
                    Text(
                        if (busy) t("جارٍ التحديث…", "Actualisation…", "Updating…")
                        else if (cur != null) t(
                            "آخر تحديث ${clock(cur.loadedAt)}",
                            "Dernière mise à jour ${clock(cur.loadedAt)}",
                            "Last update ${clock(cur.loadedAt)}"
                        ) else "",
                        color = Pal.Muted, fontSize = 11.sp
                    )
                }
            }
            HeaderChip(t("الإعدادات", "Réglages", "Settings"), onSettings)
        }
        Box(Modifier.fillMaxWidth().height(0.5.dp).background(Pal.Line))
        if (err.isNotEmpty()) {
            Text(
                t("تعذّر التحديث: $err", "Échec de l'actualisation : $err", "Update failed: $err") +
                    if (cur != null) t(
                        " — تُعرض آخر بيانات ناجحة",
                        " — dernières données valides affichées",
                        " — showing last successful data"
                    ) else "",
                color = Pal.Down, fontSize = 12.sp,
                modifier = Modifier.fillMaxWidth().background(Pal.Down.copy(alpha = 0.12f)).padding(horizontal = 16.dp, vertical = 8.dp)
            )
        }
        Box(Modifier.weight(1f).fillMaxWidth()) {
            if (cur == null) {
                if (err.isEmpty()) Text(t("جارٍ التحميل…", "Chargement…", "Loading…"), color = Pal.Muted, modifier = Modifier.padding(16.dp))
            } else {
                // السحب للأسفل = تحديث (الدائرة تظهر وتختفي بعد ثانيتين)
                PullToRefreshBox(
                    isRefreshing = pulling,
                    onRefresh = {
                        scope.launch {
                            pulling = true
                            manual++
                            delay(PULL_INDICATOR_MS)
                            pulling = false
                        }
                    },
                    modifier = Modifier.fillMaxSize()
                ) {
                    // السحب يمينًا/يسارًا للتنقل بين الخانات
                    HorizontalPager(state = pagerState, modifier = Modifier.fillMaxSize()) { page ->
                        // SelectionContainer: كل النصوص قابلة للتحديد والنسخ بالضغط المطوّل
                        SelectionContainer(Modifier.fillMaxSize()) {
                            when (page) {
                                0 -> PerfScreen(cur)
                                1 -> TradesScreen(cur)
                                2 -> ReportsScreen(cur)
                                3 -> PaperScreen(cur)
                                else -> SimulatorScreen(cur)
                            }
                        }
                    }
                }
            }
        }
        BottomBar(pagerState.currentPage) { i -> scope.launch { pagerState.animateScrollToPage(i) } }
    }
}

const val TABS_COUNT = 5

// ---------------- مكونات مشتركة ----------------
@Composable
fun HeaderChip(text: String, onClick: () -> Unit) {
    val shape = RoundedCornerShape(6.dp)
    Text(
        text, color = Pal.Text, fontSize = 12.sp,
        modifier = Modifier.clip(shape).border(0.5.dp, Pal.Line, shape).clickable(onClick = onClick)
            .padding(horizontal = 10.dp, vertical = 6.dp)
    )
}

// زر نسخ: ينسخ النص كاملاً إلى الحافظة
@Composable
fun CopyChip(text: String, label: String = t("نسخ", "Copier", "Copy")) {
    val clip = LocalClipboardManager.current
    val ctx = LocalContext.current
    val done = t("تم النسخ", "Copié", "Copied")
    HeaderChip(label) {
        clip.setText(AnnotatedString(text))
        Toast.makeText(ctx, done, Toast.LENGTH_SHORT).show()
    }
}

@Composable
fun Panel(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    val shape = RoundedCornerShape(8.dp)
    Column(
        modifier.fillMaxWidth().clip(shape).background(Pal.Card).border(0.5.dp, Pal.Line, shape).padding(12.dp),
        content = content
    )
}

@Composable
fun Heading(text: String) {
    Text(text, color = Pal.Amber, fontSize = 13.sp, fontWeight = FontWeight.Medium, letterSpacing = 0.5.sp)
}

@Composable
fun Line(a: String, b: String, color: Color = Color.Unspecified) {
    Row(
        Modifier.fillMaxWidth().padding(vertical = 5.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically
    ) {
        Text(a, color = Pal.Muted, fontSize = 13.sp, modifier = Modifier.weight(1f))
        Text(b, color = cv(color), fontSize = 13.sp, fontWeight = FontWeight.Medium, style = NumStyle)
    }
}

@Composable
fun Stat(label: String, value: String, modifier: Modifier = Modifier, color: Color = Color.Unspecified) {
    Column(modifier) {
        Text(label, color = Pal.Muted, fontSize = 11.sp)
        Text(value, color = cv(color), fontSize = 14.sp, fontWeight = FontWeight.Medium, style = NumStyle)
    }
}

@Composable
fun Tile(label: String, value: String, modifier: Modifier = Modifier, color: Color = Color.Unspecified) {
    val shape = RoundedCornerShape(8.dp)
    Column(
        modifier.clip(shape).background(Pal.Card).border(0.5.dp, Pal.Line, shape)
            .padding(horizontal = 12.dp, vertical = 10.dp)
    ) {
        Text(label, color = Pal.Muted, fontSize = 11.sp)
        Text(value, color = cv(color), fontSize = 18.sp, fontWeight = FontWeight.Medium, style = NumStyle)
    }
}

@Composable
fun TypeTag(text: String) {
    val shape = RoundedCornerShape(4.dp)
    Text(
        text, color = Pal.Amber, fontSize = 10.sp,
        modifier = Modifier.border(0.5.dp, Pal.Amber.copy(alpha = 0.6f), shape).padding(horizontal = 6.dp, vertical = 2.dp)
    )
}

@Composable
fun Seg(text: String, on: Boolean, modifier: Modifier = Modifier, onClick: () -> Unit) {
    val shape = RoundedCornerShape(6.dp)
    Box(
        modifier.clip(shape)
            .background(if (on) Pal.Amber else Color.Transparent)
            .border(0.5.dp, if (on) Pal.Amber else Pal.Line, shape)
            .clickable(onClick = onClick)
            .padding(vertical = 8.dp),
        contentAlignment = Alignment.Center
    ) {
        Text(text, color = if (on) Color.Black else Pal.Muted, fontSize = 12.sp, fontWeight = FontWeight.Medium, maxLines = 1)
    }
}

@Composable
fun EquityCurve(values: List<Double>, modifier: Modifier = Modifier) {
    Canvas(modifier) {
        val w = size.width
        val h = size.height
        for (g in 1..3) {
            val y = h * g / 4f
            drawLine(Pal.Line, Offset(0f, y), Offset(w, y), 1f)
        }
        if (values.size < 2) return@Canvas
        val step = maxOf(1, values.size / 240)
        val pts = ArrayList<Double>()
        var idx = 0
        while (idx < values.size) {
            pts.add(values[idx])
            idx += step
        }
        if ((values.size - 1) % step != 0) pts.add(values.last())
        val lo = minOf(pts.minOrNull() ?: 0.0, 0.0)
        val hi = maxOf(pts.maxOrNull() ?: 0.0, 0.0)
        val rng = if (hi - lo < 1e-9) 1.0 else hi - lo
        val pad = 6.dp.toPx()
        fun yOf(v: Double): Float = (h - pad - ((v - lo) / rng * (h - 2 * pad))).toFloat()
        fun xOf(k: Int): Float = w * k / (pts.size - 1).toFloat()
        val zy = yOf(0.0)
        drawLine(Pal.Muted.copy(alpha = 0.35f), Offset(0f, zy), Offset(w, zy), 1f)
        val path = Path()
        pts.forEachIndexed { k, v ->
            if (k == 0) path.moveTo(xOf(k), yOf(v)) else path.lineTo(xOf(k), yOf(v))
        }
        drawPath(path, Pal.Amber, style = Stroke(width = 2.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round))
        drawCircle(Pal.Amber, 3.5.dp.toPx(), Offset(xOf(pts.size - 1), yOf(pts.last())))
    }
}

@Composable
fun RangeBar(sl: Double, entry: Double, price: Double, tp: Double) {
    val span = tp - sl
    val fp = ((price - sl) / span).coerceIn(0.0, 1.0).toFloat()
    val fe = ((entry - sl) / span).coerceIn(0.0, 1.0).toFloat()
    val col = if (price >= entry) Pal.Up else Pal.Down
    CompositionLocalProvider(LocalLayoutDirection provides LayoutDirection.Ltr) {
        Column {
            Canvas(Modifier.fillMaxWidth().height(12.dp)) {
                val w = size.width
                val cy = size.height / 2f
                val th = 3.dp.toPx()
                drawLine(Pal.Line, Offset(0f, cy), Offset(w, cy), th, StrokeCap.Round)
                drawLine(col, Offset(w * fe, cy), Offset(w * fp, cy), th, StrokeCap.Round)
                drawLine(Pal.Muted, Offset(w * fe, cy - 5.dp.toPx()), Offset(w * fe, cy + 5.dp.toPx()), 1.dp.toPx())
                drawCircle(Pal.Amber, 5.dp.toPx(), Offset(w * fp, cy))
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Text("SL", color = Pal.Down, fontSize = 10.sp)
                Text("TP1", color = Pal.Up, fontSize = 10.sp)
            }
        }
    }
}

@Composable
fun NavIcon(kind: Int, color: Color) {
    Canvas(Modifier.size(22.dp)) {
        val s = size.width
        val sw = 1.8.dp.toPx()
        val st = Stroke(width = sw, cap = StrokeCap.Round, join = StrokeJoin.Round)
        when (kind) {
            0 -> repeat(3) { i ->
                val y = s * (0.26f + 0.24f * i)
                drawLine(color, Offset(s * 0.38f, y), Offset(s * 0.9f, y), strokeWidth = sw, cap = StrokeCap.Round)
                drawCircle(color, s * 0.055f, Offset(s * 0.14f, y))
            }
            1 -> {
                val p = Path()
                p.moveTo(s * 0.1f, s * 0.72f)
                p.lineTo(s * 0.38f, s * 0.46f)
                p.lineTo(s * 0.58f, s * 0.62f)
                p.lineTo(s * 0.9f, s * 0.24f)
                drawPath(p, color, style = st)
            }
            2 -> {
                drawRoundRect(
                    color, topLeft = Offset(s * 0.2f, s * 0.1f), size = Size(s * 0.6f, s * 0.8f),
                    cornerRadius = CornerRadius(2.dp.toPx()), style = st
                )
                drawLine(color, Offset(s * 0.34f, s * 0.38f), Offset(s * 0.66f, s * 0.38f), strokeWidth = sw, cap = StrokeCap.Round)
                drawLine(color, Offset(s * 0.34f, s * 0.58f), Offset(s * 0.66f, s * 0.58f), strokeWidth = sw, cap = StrokeCap.Round)
            }
            3 -> {
                val p = Path()
                p.moveTo(s * 0.4f, s * 0.1f)
                p.lineTo(s * 0.4f, s * 0.42f)
                p.lineTo(s * 0.15f, s * 0.85f)
                p.lineTo(s * 0.85f, s * 0.85f)
                p.lineTo(s * 0.6f, s * 0.42f)
                p.lineTo(s * 0.6f, s * 0.1f)
                drawPath(p, color, style = st)
                drawLine(color, Offset(s * 0.32f, s * 0.1f), Offset(s * 0.68f, s * 0.1f), strokeWidth = sw, cap = StrokeCap.Round)
            }
            else -> {
                drawRoundRect(
                    color, topLeft = Offset(s * 0.1f, s * 0.24f), size = Size(s * 0.8f, s * 0.56f),
                    cornerRadius = CornerRadius(3.dp.toPx()), style = st
                )
                drawCircle(color, s * 0.05f, Offset(s * 0.72f, s * 0.52f))
            }
        }
    }
}

@Composable
fun BottomBar(sel: Int, onSel: (Int) -> Unit) {
    val labels = tabLabels()
    Column {
        Box(Modifier.fillMaxWidth().height(0.5.dp).background(Pal.Line))
        Row(Modifier.fillMaxWidth().background(Pal.Bg)) {
            labels.forEachIndexed { i, label ->
                val on = sel == i
                val c = if (on) Pal.Amber else Pal.Muted
                Column(
                    Modifier.weight(1f).clickable { onSel(i) },
                    horizontalAlignment = Alignment.CenterHorizontally
                ) {
                    Box(Modifier.fillMaxWidth().height(2.dp).background(if (on) Pal.Amber else Color.Transparent))
                    Spacer(Modifier.height(8.dp))
                    NavIcon(TAB_ICONS[i], c)
                    Spacer(Modifier.height(3.dp))
                    Text(label, color = c, fontSize = 10.sp, maxLines = 1)
                    Spacer(Modifier.height(8.dp))
                }
            }
        }
    }
}

@Composable
fun SectionNotice(info: SectionInfo) {
    if (!info.ok) {
        val why = info.error.ifBlank { t("لم يُنشر بعد", "pas encore publiée", "not published yet") }
        Text(
            t("القسم غير متاح حالياً: $why", "Section indisponible : $why", "Section unavailable: $why"),
            color = Pal.Down, fontSize = 12.sp
        )
    } else if (info.stale) {
        Text(
            t(
                "بيانات قديمة (آخر نجاح ${localTime(info.updatedAt)}) — السبب: ${info.error}",
                "Données obsolètes (dernier succès ${localTime(info.updatedAt)}) — cause : ${info.error}",
                "Stale data (last success ${localTime(info.updatedAt)}) — reason: ${info.error}"
            ),
            color = Pal.Amber, fontSize = 12.sp
        )
    } else {
        Text(
            t(
                "آخر تحديث للقسم: ${localTime(info.updatedAt)}",
                "Dernière mise à jour de la section : ${localTime(info.updatedAt)}",
                "Section last updated: ${localTime(info.updatedAt)}"
            ),
            color = Pal.Muted, fontSize = 11.sp
        )
    }
}

@Composable
fun NoReports(err: String) {
    Panel {
        Text(t("التقارير غير متاحة بعد", "Rapports pas encore disponibles", "Reports not available yet"), fontWeight = FontWeight.Medium)
        Spacer(Modifier.height(4.dp))
        Text(
            err.ifBlank {
                t(
                    "شغّل workflow باسم Export App Data مرة واحدة يدوياً من تبويب Actions.",
                    "Lancez une fois manuellement le workflow Export App Data depuis l'onglet Actions.",
                    "Run the Export App Data workflow once manually from the Actions tab."
                )
            },
            color = Pal.Muted, fontSize = 13.sp
        )
    }
}

// بطاقة تقرير: زر النسخ يعمل حتى والبطاقة مطويّة
@Composable
fun ReportCard(title: String, body: String) {
    var open by remember { mutableStateOf(false) }
    Panel {
        Row(
            Modifier.fillMaxWidth().clickable { open = !open },
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text(title, fontWeight = FontWeight.Medium, fontSize = 14.sp, modifier = Modifier.weight(1f))
            CopyChip("$title\n\n$body")
            Spacer(Modifier.width(10.dp))
            Text(if (open) "▴" else "▾", color = Pal.Amber)
        }
        if (open) {
            Spacer(Modifier.height(8.dp))
            Text(body, fontSize = 12.sp, lineHeight = 18.sp, fontFamily = FontFamily.Monospace)
        }
    }
}

fun LazyListScope.messageItems(prefix: String, messages: List<String>) {
    itemsIndexed(messages, key = { i, _ -> prefix + "-m" + i }) { _, m ->
        ReportCard(titleOf(m), cleanBody(m))
    }
}

fun LazyListScope.textSectionItems(prefix: String, heading: String, sec: TextSection?) {
    item(key = prefix + "-h") { Heading(heading) }
    if (sec == null) {
        item(key = prefix + "-none") {
            Text(t("القسم غير موجود في التقرير.", "Section absente du rapport.", "Section not found in the report."), color = Pal.Muted)
        }
        return
    }
    item(key = prefix + "-i") { SectionNotice(sec.info) }
    messageItems(prefix, sec.messages)
    if (sec.notes.isNotEmpty()) {
        item(key = prefix + "-n") {
            Text(sec.notes.joinToString("\n"), color = Pal.Muted, fontSize = 11.sp)
        }
    }
}

// ---- الصفقات ----
@Composable
fun PositionCard(p: OpenPos, price: Double?) {
    val chg = if (price != null && p.entry > 0) (price - p.entry) / p.entry * 100.0 else null
    Panel {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(p.symbol.removeSuffix("USDT"), fontSize = 16.sp, fontWeight = FontWeight.Medium, style = NumStyle)
                Text("/USDT", color = Pal.Muted, fontSize = 12.sp, style = NumStyle)
                Spacer(Modifier.width(8.dp))
                TypeTag(typeLabel(p.type))
            }
            Text(
                if (chg != null) pct(chg) else "—",
                color = if (chg != null) cv(pctColor(chg)) else Pal.Muted,
                fontSize = 18.sp, fontWeight = FontWeight.Medium, style = NumStyle
            )
        }
        if (price != null && !p.sl.isNaN() && !p.tp1.isNaN() && p.tp1 > p.sl) {
            Spacer(Modifier.height(10.dp))
            RangeBar(p.sl, p.entry, price, p.tp1)
        }
        Spacer(Modifier.height(8.dp))
        Row(Modifier.fillMaxWidth()) {
            Stat(t("الدخول", "Entrée", "Entry"), num(p.entry), Modifier.weight(1f))
            Stat(t("السعر الحالي", "Prix actuel", "Current price"), if (price != null) num(price) else "—", Modifier.weight(1f))
        }
        Spacer(Modifier.height(6.dp))
        Row(Modifier.fillMaxWidth()) {
            Stat("TP1", num(p.tp1), Modifier.weight(1f), Pal.Up)
            Stat("SL", num(p.sl), Modifier.weight(1f), Pal.Down)
        }
        Spacer(Modifier.height(6.dp))
        if (p.partialDone || p.beDone || p.trailActive) {
            Spacer(Modifier.height(6.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                if (p.partialDone) Badge(t("جزئي منفّذ", "Partiel fait", "Partial taken"), Pal.Up)
                else if (p.beDone) Badge(t("حماية التعادل", "Protégé (BE)", "Breakeven set"), Pal.Amber)
                if (p.trailActive) Badge(t("تتبّع مفعّل", "Trailing actif", "Trailing on"), Pal.Amber)
            }
        }
        Spacer(Modifier.height(6.dp))
        Text(
            t("فُتحت ${p.openedAt}", "Ouverte ${p.openedAt}", "Opened ${p.openedAt}"),
            color = Pal.Muted, fontSize = 11.sp
        )
    }
}

// شارة صغيرة لحالة إدارة الصفقة (تعادل/جزئي/تتبع)
@Composable
fun Badge(text: String, color: Color) {
    val shape = RoundedCornerShape(4.dp)
    Text(
        text, color = color, fontSize = 10.sp,
        modifier = Modifier.border(0.5.dp, color.copy(alpha = 0.6f), shape)
            .padding(horizontal = 6.dp, vertical = 2.dp)
    )
}

// خانة نوع داخل شاشة الصفقات: الاسم + عدد الصفقات المفتوحة
@Composable
fun TypeSeg(label: String, count: Int, on: Boolean, modifier: Modifier = Modifier, onClick: () -> Unit) {
    val shape = RoundedCornerShape(6.dp)
    Column(
        modifier.clip(shape)
            .background(if (on) Pal.Amber else Color.Transparent)
            .border(0.5.dp, if (on) Pal.Amber else Pal.Line, shape)
            .clickable(onClick = onClick)
            .padding(vertical = 7.dp),
        horizontalAlignment = Alignment.CenterHorizontally
    ) {
        Text(label, color = if (on) Color.Black else Pal.Text, fontSize = 11.sp, fontWeight = FontWeight.Medium, maxLines = 1)
        Text("$count", color = if (on) Color.Black else Pal.Amber, fontSize = 13.sp, fontWeight = FontWeight.Medium, style = NumStyle)
    }
}

@Composable
fun TradesScreen(snap: Snapshot) {
    var sel by remember { mutableIntStateOf(0) }   // 0..5 = رسمية، مبكرة، انفجار، تجريبية، رسمية-2، مبكرة-2
    val kind = TYPE_ORDER[sel.coerceIn(0, TYPE_ORDER.size - 1)]
    val shown = (snap.open + snap.shadowOpen).filter { it.type == kind }
    val segScroll = rememberScrollState()
    Column(Modifier.fillMaxSize()) {
        Row(
            Modifier.fillMaxWidth().horizontalScroll(segScroll)
                .padding(start = 12.dp, end = 12.dp, top = 12.dp, bottom = 4.dp),
            horizontalArrangement = Arrangement.spacedBy(6.dp)
        ) {
            TYPE_ORDER.forEachIndexed { i, k ->
                val cnt = (snap.open + snap.shadowOpen).count { it.type == k }
                TypeSeg(typeLabel(k), cnt, i == sel, Modifier.width(78.dp)) { sel = i }
            }
        }
        LazyColumn(
            Modifier.fillMaxSize(),
            contentPadding = PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            item {
                Row(
                    Modifier.fillMaxWidth().padding(horizontal = 4.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Heading(
                        t(
                            "الصفقات المفتوحة — ${typeLabel(kind)}",
                            "Trades ouverts — ${typeLabel(kind)}",
                            "Open trades — ${typeLabel(kind)}"
                        )
                    )
                    Text("${shown.size}", color = Pal.Amber, fontSize = 13.sp, style = NumStyle)
                }
            }
            if (typeFrozen(kind)) {
                item {
                    Text(
                        t(
                            "نوع مجمّد (قرار 28 ديسمبر): لا صفقات جديدة — ما يظهر هنا هو ما بقي مفتوحًا فقط.",
                            "Type gelé (décision 28 déc.) : aucun nouveau trade — seuls les positions encore ouvertes apparaissent.",
                            "Frozen type (28 Dec decision): no new trades — only positions still open show here."
                        ),
                        color = Pal.Amber, fontSize = 12.sp
                    )
                }
            }
            if (kind == "official_v2" || kind == "early_v2") {
                item {
                    Text(
                        t(
                            "قياس ظلي: بلا تنبيه ولا محفظة وهمية، بعدّاد من الصفر.",
                            "Mesure fantôme : sans alerte ni portefeuille fictif, compteur à zéro.",
                            "Shadow measurement: no alerts, no paper wallet, counter from zero."
                        ),
                        color = Pal.Muted, fontSize = 12.sp
                    )
                }
            }
            if (shown.isEmpty()) {
                item {
                    Panel {
                        Text(
                            t(
                                "لا توجد صفقات ${typeLabel(kind)} مفتوحة حالياً.",
                                "Aucun trade ${typeLabel(kind)} ouvert actuellement.",
                                "No open ${typeLabel(kind)} trades right now."
                            ),
                            color = Pal.Muted, fontSize = 13.sp
                        )
                    }
                }
            }
            items(shown) { p -> PositionCard(p, snap.prices[p.symbol]) }
        }
    }
}

// ---- الأداء (الإحصائيات + P&L لكل نوع، من الأرشيف الكامل) ----
@Composable
fun SummaryLines(s: Summary) {
    if (s.n == 0) {
        Text(t("لا توجد صفقات.", "Aucun trade.", "No trades."), color = Pal.Muted, fontSize = 13.sp)
        return
    }
    val wr = s.wins * 100.0 / s.n
    Line(t("عدد الصفقات", "Nombre de trades", "Number of trades"), "${s.n}")
    Line(t("فوز / خسارة / متعادل", "Gains / Pertes / Neutres", "Wins / Losses / Flat"), "${s.wins} / ${s.losses} / ${s.flat}")
    Line(t("نسبة النجاح", "Taux de réussite", "Win rate"), String.format(Locale.US, "%.1f%%", wr))
    Line(t("متوسط صافي/صفقة", "Net moyen/trade", "Avg net/trade"), pct(s.avg), pctColor(s.avg))
    Line(t("متوسط الربح", "Gain moyen", "Avg win"), pct(s.avgWin), pctColor(s.avgWin))
    Line(t("متوسط الخسارة", "Perte moyenne", "Avg loss"), pct(s.avgLoss), pctColor(s.avgLoss))
    Line("Profit Factor", if (s.pf.isInfinite()) "∞" else String.format(Locale.US, "%.2f", s.pf))
    Line(t("فاصل 95%", "Intervalle 95 %", "95% interval"), "${pct(s.ciLow)} → ${pct(s.ciHigh)}")
}

@Composable
fun PerfScreen(snap: Snapshot) {
    val overall = remember(snap) { summarize(snap.trades) }
    val curve = remember(snap) {
        var acc = 0.0
        val out = ArrayList<Double>()
        out.add(0.0)
        for (tr in snap.trades) {
            val n = tr.net ?: continue
            acc += n
            out.add(acc)
        }
        out
    }
    val total = curve.last()
    val byType = remember(snap) { snap.trades.groupBy { it.type } }
    val types = TYPE_ORDER.filter { byType.containsKey(it) } + byType.keys.filter { it !in TYPE_ORDER }
    val reasons = remember(snap) { snap.trades.groupingBy { it.reason }.eachCount().entries.sortedByDescending { it.value } }
    val maxC = reasons.maxOfOrNull { it.value } ?: 1
    val perfTitle = t(
        "الأداء الكلي (صافي بعد عمولة ${FEE_PCT}%)",
        "Performance globale (net après frais ${FEE_PCT} %)",
        "Overall performance (net after ${FEE_PCT}% fees)"
    )
    val totalWord = t("الإجمالي", "Total", "Total")
    // نص الأداء الكامل للنسخ
    val copyAll = buildString {
        appendLine("$perfTitle: ${pct(total)}")
        appendLine()
        append(summaryCopy(totalWord, overall))
        for (ty in types) {
            appendLine()
            appendLine()
            append(summaryCopy(typeLabel(ty), summarize(byType[ty] ?: emptyList())))
        }
    }
    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = PaddingValues(12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        item { RegimeCard(snap.reports?.market) }
        item {
            Panel {
                Row(
                    Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(perfTitle, color = Pal.Muted, fontSize = 12.sp, modifier = Modifier.weight(1f))
                    CopyChip(copyAll)
                }
                Text(pct(total), color = cv(pctColor(total)), fontSize = 30.sp, fontWeight = FontWeight.Medium, style = NumStyle)
                Text(
                    t(
                        "مجموع صافي نسب كل الصفقات المغلقة",
                        "Somme des % nets de tous les trades clôturés",
                        "Sum of net % of all closed trades"
                    ),
                    color = Pal.Muted, fontSize = 11.sp
                )
                Spacer(Modifier.height(10.dp))
                EquityCurve(curve, Modifier.fillMaxWidth().height(110.dp))
            }
        }
        if (overall.n > 0) {
            val wr = overall.wins * 100.0 / overall.n
            item {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Tile(t("نسبة النجاح", "Taux de réussite", "Win rate"), String.format(Locale.US, "%.1f%%", wr), Modifier.weight(1f))
                    Tile(
                        "Profit Factor",
                        if (overall.pf.isInfinite()) "∞" else String.format(Locale.US, "%.2f", overall.pf),
                        Modifier.weight(1f)
                    )
                }
            }
            item {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Tile(t("عدد الصفقات", "Nombre de trades", "Number of trades"), "${overall.n}", Modifier.weight(1f))
                    Tile(t("متوسط صافي/صفقة", "Net moyen/trade", "Avg net/trade"), pct(overall.avg), Modifier.weight(1f), pctColor(overall.avg))
                }
            }
        }
        item {
            Panel {
                Heading(t("التفاصيل", "Détails", "Details"))
                Spacer(Modifier.height(4.dp))
                SummaryLines(overall)
            }
        }
        items(types) { ty ->
            val s = summarize(byType[ty] ?: emptyList())
            Panel {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(typeLabel(ty), fontWeight = FontWeight.Medium)
                    if (typeFrozen(ty)) {
                        Spacer(Modifier.width(8.dp))
                        Badge(t("مجمّد", "gelé", "frozen"), Pal.Amber)
                    }
                }
                Spacer(Modifier.height(4.dp))
                SummaryLines(s)
            }
        }
        item {
            Panel {
                Heading(t("القياس الظلي — رسمية-2 ومبكرة-2", "Mesure fantôme — Officielle-2 et Précoce-2", "Shadow measurement — Official-2 and Early-2"))
                Spacer(Modifier.height(6.dp))
                if (snap.shadowClosed.isEmpty()) {
                    Text(
                        t(
                            "لا صفقات ظلية مغلقة بعد.",
                            "Aucun trade fantôme clôturé pour l'instant.",
                            "No closed shadow trades yet."
                        ),
                        color = Pal.Muted, fontSize = 13.sp
                    )
                } else {
                    listOf("official_v2", "early_v2").forEachIndexed { idx, ty ->
                        if (idx > 0) Spacer(Modifier.height(10.dp))
                        Text(typeLabel(ty), fontWeight = FontWeight.Medium)
                        Spacer(Modifier.height(4.dp))
                        SummaryLines(summarize(snap.shadowClosed.filter { it.type == ty }))
                    }
                }
                Spacer(Modifier.height(6.dp))
                Text(
                    t(
                        "بلا تنبيه ولا محفظة وهمية — تُحفظ في ملفين منفصلين عن الأصلية.",
                        "Sans alerte ni portefeuille fictif — fichiers séparés des originaux.",
                        "No alerts, no paper wallet — stored in files separate from the originals."
                    ),
                    color = Pal.Muted, fontSize = 11.sp
                )
            }
        }
        item {
            Panel {
                Heading(t("أسباب الإغلاق", "Raisons de clôture", "Close reasons"))
                Spacer(Modifier.height(6.dp))
                reasons.forEach { r ->
                    Column(Modifier.padding(vertical = 4.dp)) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            Text(reasonLabel(r.key), fontSize = 13.sp)
                            Text("${r.value}", fontSize = 13.sp, style = NumStyle)
                        }
                        Spacer(Modifier.height(3.dp))
                        Box(Modifier.fillMaxWidth().height(3.dp).background(Pal.Line)) {
                            Box(
                                Modifier.fillMaxWidth(r.value.toFloat() / maxC.toFloat()).height(3.dp)
                                    .background(Pal.Amber.copy(alpha = 0.8f))
                            )
                        }
                    }
                }
            }
        }
        item {
            Panel {
                Heading(t("البيانات المحمّلة", "Données chargées", "Loaded data"))
                Spacer(Modifier.height(4.dp))
                Line(t("إجمالي الصفقات المغلقة", "Total des trades clôturés", "Total closed trades"), "${snap.trades.size}")
                Line(t("ظلية مفتوحة", "Fantômes ouvertes", "Shadow open"), "${snap.shadowOpen.size}")
                Line(t("ظلية مغلقة", "Fantômes clôturées", "Shadow closed"), "${snap.shadowClosed.size}")
                Line(t("journal نشط", "journal actif", "active journal"), "${snap.activeCount}")
                Line(
                    t("أرشيف", "Archive", "Archive"),
                    "${snap.archiveCount} (${snap.archiveFiles} " +
                        t("ملف", "fichiers", "files") + " / ${snap.gists} Gist)"
                )
            }
        }
    }
}

// ---- التقارير (trade_stats + market_regime_report) ----
// ملاحظة: نصوص التقارير نفسها تُولَّد بالعربية من سكربتات Python وتُعرض كما هي
@Composable
fun ReportsScreen(snap: Snapshot) {
    val rep = snap.reports
    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = PaddingValues(12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        if (rep == null) {
            item { NoReports(snap.reportsError) }
        } else {
            item {
                Row(
                    Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        t(
                            "آخر تصدير: ${localTime(rep.generatedAt)}",
                            "Dernier export : ${localTime(rep.generatedAt)}",
                            "Last export: ${localTime(rep.generatedAt)}"
                        ),
                        color = Pal.Muted, fontSize = 11.sp
                    )
                    CopyChip(
                        listOf(sectionText(rep.tradeStats), sectionText(rep.regime))
                            .filter { it.isNotBlank() }.joinToString("\n\n"),
                        t("نسخ الكل", "Tout copier", "Copy all")
                    )
                }
            }
            textSectionItems("ts", t("تقرير الصفقات (trade_stats)", "Rapport des trades (trade_stats)", "Trades report (trade_stats)"), rep.tradeStats)
            textSectionItems("mr", t("نظام السوق (market_regime)", "Régime de marché (market_regime)", "Market regime (market_regime)"), rep.regime)
        }
    }
}

// ---- المحاكي ----
@Composable
fun SimulatorScreen(snap: Snapshot) {
    val rep = snap.reports
    val sec = rep?.sim
    var sel by remember { mutableIntStateOf(0) }
    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = PaddingValues(12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        if (rep == null) {
            item { NoReports(snap.reportsError) }
        } else if (sec == null) {
            item {
                Text(
                    t("قسم المحاكي غير موجود في التقرير.", "Section simulateur absente du rapport.", "Simulator section not found in the report."),
                    color = Pal.Muted
                )
            }
        } else {
            item { SectionNotice(sec.info) }
            if (sec.presets.isEmpty()) {
                item {
                    Text(
                        t("لا توجد نتائج محاكاة متاحة.", "Aucun résultat de simulation disponible.", "No simulation results available."),
                        color = Pal.Muted
                    )
                }
            } else {
                val idx = sel.coerceIn(0, sec.presets.size - 1)
                val p = sec.presets[idx]
                item {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        sec.presets.forEachIndexed { i, pr ->
                            Seg(presetLabel(pr), i == idx, Modifier.weight(1f)) { sel = i }
                        }
                    }
                }
                item {
                    Panel {
                        Text(
                            t("الرصيد النهائي — ${presetLabel(p)}", "Solde final — ${presetLabel(p)}", "Final balance — ${presetLabel(p)}"),
                            color = Pal.Muted, fontSize = 12.sp
                        )
                        Text(usdPlain(p.finalBalance), fontSize = 28.sp, fontWeight = FontWeight.Medium, style = NumStyle)
                        Text(usd(p.totalProfit), color = cv(pctColor(p.totalProfit)), fontSize = 14.sp, style = NumStyle)
                        Spacer(Modifier.height(8.dp))
                        Line(t("رأس المال", "Capital", "Capital"), usdPlain(p.capital))
                        Line(t("إجمالي الربح", "Profit total", "Total profit"), usd(p.totalProfit), pctColor(p.totalProfit))
                        Line(t("صفقات منفّذة", "Trades exécutés", "Executed trades"), "${p.n}")
                        Line(t("فوز / خسارة", "Gains / Pertes", "Wins / Losses"), "${p.wins} / ${p.losses}")
                        if (p.skipped > 0) Line(t("صفقات متخطّاة", "Trades ignorés", "Skipped trades"), "${p.skipped}")
                        Line(t("أقصى صفقات متزامنة", "Max trades simultanés", "Max concurrent trades"), "${p.maxConcurrent}")
                    }
                }
                if (p.byType.isNotEmpty()) {
                    item {
                        Panel {
                            Heading(t("حسب النوع", "Par type", "By type"))
                            Spacer(Modifier.height(4.dp))
                            p.byType.forEach { ts ->
                                Line(
                                    "${typeLabel(ts.type)} (${ts.count})",
                                    usd(ts.profit), pctColor(ts.profit)
                                )
                            }
                        }
                    }
                }
                item { ReportCard(t("التقرير الكامل", "Rapport complet", "Full report"), cleanBody(p.text)) }
            }
        }
    }
}

// ---- المحفظة الوهمية: بيان المحفظة الرئيسية ----
@Composable
fun MainPortfolioStatement(sec: PaperSection) {
    val main = sec.rows.firstOrNull { it.key == "main" }
    val equity = sec.initial + sec.realized                   // رأس المال + الربح/الخسارة المحقّق
    val locked = (equity - sec.available).coerceAtLeast(0.0)  // محجوز في صفقات مفتوحة
    val roi = if (sec.initial > 0) sec.realized / sec.initial * 100.0 else 0.0

    val lblValue = t("قيمة المحفظة", "Valeur du portefeuille", "Portfolio value")
    val lblRealized = t("ربح/خسارة محقّق", "Gain/perte réalisé", "Realized P&L")
    val lblInitial = t("رأس المال الابتدائي", "Capital initial", "Initial capital")
    val lblAvail = t("المتاح للدخول", "Disponible pour entrer", "Available to enter")
    val lblLocked = t("محجوز في صفقات مفتوحة", "Engagé dans des trades ouverts", "Locked in open trades")
    val lblOpen = t("صفقات مفتوحة", "Trades ouverts", "Open trades")
    val lblClosed = t("صفقات مغلقة", "Trades clôturés", "Closed trades")
    val lblWr = t("نسبة النجاح", "Taux de réussite", "Win rate")
    val lblAvg = t("متوسط صافي/صفقة", "Net moyen/trade", "Avg net/trade")

    val copyText = buildString {
        appendLine(t("بيان المحفظة الرئيسية", "Relevé du portefeuille principal", "Main portfolio statement"))
        appendLine("$lblValue: ${usdPlain(equity)}")
        appendLine("$lblRealized: ${usd(sec.realized)} (${pct(roi)})")
        appendLine("$lblInitial: ${usdPlain(sec.initial)}")
        appendLine("$lblAvail: ${usdPlain(sec.available)}")
        appendLine("$lblLocked: ${usdPlain(locked)}")
        append("$lblOpen: ${sec.openCount}")
        if (main != null && main.n > 0) {
            appendLine()
            appendLine("$lblClosed: ${main.n}")
            appendLine("$lblWr: ${String.format(Locale.US, "%.0f%%", main.wr)}")
            append("$lblAvg: ${pct(main.mean)}")
        }
    }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Panel {
            Row(
                Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Heading(t("المحفظة الرئيسية", "Portefeuille principal", "Main portfolio"))
                CopyChip(copyText)
            }
            Spacer(Modifier.height(6.dp))
            Text(
                "$lblValue " + t("(رأس المال + المحقّق)", "(capital + réalisé)", "(capital + realized)"),
                color = Pal.Muted, fontSize = 12.sp
            )
            Text(usdPlain(equity), fontSize = 30.sp, fontWeight = FontWeight.Medium, style = NumStyle)
            Text(
                "${usd(sec.realized)}  (${pct(roi)})",
                color = cv(pctColor(sec.realized)), fontSize = 14.sp, style = NumStyle
            )
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Tile(lblAvail, usdPlain(sec.available), Modifier.weight(1f))
            Tile(t("محجوز في صفقات", "Engagé en trades", "Locked in trades"), usdPlain(locked), Modifier.weight(1f))
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Tile(lblOpen, "${sec.openCount}", Modifier.weight(1f))
            Tile(lblInitial, usdPlain(sec.initial), Modifier.weight(1f))
        }
        if (main != null && main.n > 0) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Tile(lblWr, String.format(Locale.US, "%.0f%%", main.wr), Modifier.weight(1f))
                Tile(lblAvg, pct(main.mean), Modifier.weight(1f), pctColor(main.mean))
            }
        }
        Panel {
            Heading(t("التفاصيل", "Détails", "Details"))
            Spacer(Modifier.height(4.dp))
            Line(lblInitial, usdPlain(sec.initial))
            Line(lblRealized, usd(sec.realized), pctColor(sec.realized))
            Line(lblValue, usdPlain(equity))
            Line(lblAvail, usdPlain(sec.available))
            Line(lblLocked, usdPlain(locked))
            Line(lblOpen, "${sec.openCount}")
            if (main != null && main.n > 0) {
                Line(lblClosed, "${main.n}")
                Line(t("ربح الصفقات المغلقة", "Gain des trades clôturés", "Closed trades profit"), usd(main.totalUsd), pctColor(main.totalUsd))
            }
        }
    }
}

@Composable
fun PaperScreen(snap: Snapshot) {
    val rep = snap.reports
    val sec = rep?.paper
    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = PaddingValues(12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        if (rep == null) {
            item { NoReports(snap.reportsError) }
        } else if (sec == null) {
            item {
                Text(
                    t(
                        "قسم المحفظة الوهمية غير موجود في التقرير.",
                        "Section portefeuille fictif absente du rapport.",
                        "Paper portfolio section not found in the report."
                    ),
                    color = Pal.Muted
                )
            }
        } else {
            item { SectionNotice(sec.info) }
            item { MainPortfolioStatement(sec) }
            if (sec.rows.isNotEmpty()) {
                item {
                    Heading(
                        t(
                            "مقارنة المحافظ (حسب الربح بالدولار)",
                            "Comparaison des portefeuilles (par profit en $)",
                            "Portfolios comparison (by profit in $)"
                        )
                    )
                }
                val ranked = sec.rows.sortedWith(
                    compareBy<PaperRow> { if (it.n == 0) 1 else 0 }.thenByDescending { it.totalUsd }
                )
                itemsIndexed(ranked, key = { i, _ -> "pf$i" }) { i, r ->
                    Panel {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text("${i + 1}", color = Pal.Amber, fontSize = 15.sp, fontWeight = FontWeight.Medium, style = NumStyle)
                            Spacer(Modifier.width(10.dp))
                            Text(paperLabel(r), fontWeight = FontWeight.Medium)
                        }
                        Spacer(Modifier.height(4.dp))
                        if (r.n == 0) {
                            Text(t("لا صفقات مغلقة بعد", "Aucun trade clôturé", "No closed trades yet"), color = Pal.Muted, fontSize = 13.sp)
                        } else {
                            val roi = if (r.cap > 0) r.totalUsd / r.cap * 100.0 else 0.0
                            Line(t("عدد الصفقات", "Nombre de trades", "Number of trades"), "${r.n}")
                            Line(t("نسبة النجاح", "Taux de réussite", "Win rate"), String.format(Locale.US, "%.0f%%", r.wr))
                            Line(t("متوسط صافي/صفقة", "Net moyen/trade", "Avg net/trade"), pct(r.mean), pctColor(r.mean))
                            Line(
                                t("الربح", "Profit", "Profit"),
                                "${usd(r.totalUsd)} (${pct(roi)} " + t("من", "sur", "of") + " ${usdPlain(r.cap)})",
                                pctColor(r.totalUsd)
                            )
                        }
                    }
                }
            }
            if (sec.messages.isNotEmpty()) {
                item { Heading(t("التقارير التفصيلية", "Rapports détaillés", "Detailed reports")) }
                messageItems("pp", sec.messages)
            }
        }
    }
}

@Composable
fun RegimeCard(m: MarketNow?) {
    val (label, color) = when (m?.regime) {
        "trending_up" -> Pair(t("صاعد", "Haussier", "Uptrend"), Pal.Up)
        "trending_down" -> Pair(t("نازل", "Baissier", "Downtrend"), Pal.Down)
        "ranging" -> Pair(t("عرضي", "Latéral", "Ranging"), Pal.Amber)
        else -> Pair("—", Pal.Muted)
    }
    val hint = when (m?.regime) {
        "trending_up" -> t("البوت يقبل كل الإشارات", "Le bot accepte tous les signaux", "Bot accepts all signals")
        "ranging" -> t("البوت يقبل الإشارات الصارمة فقط", "Signaux stricts uniquement", "Strict signals only")
        "trending_down" -> t("البوت موقوف عن الإشارات الجديدة", "Aucun nouveau signal", "No new signals")
        else -> ""
    }
    Panel {
        Text(t("وضع السوق (BTCUSDT)", "Régime du marché (BTCUSDT)", "Market regime (BTCUSDT)"), color = Pal.Muted, fontSize = 12.sp)
        Text(label, color = color, fontSize = 26.sp, fontWeight = FontWeight.Medium)
        if (hint.isNotEmpty()) Text(hint, color = Pal.Muted, fontSize = 12.sp)
        if (m != null) SectionNotice(m.info)
        else Text(t("شغّل Export App Data مرة", "Lancez Export App Data une fois", "Run Export App Data once"), color = Pal.Muted, fontSize = 11.sp)
    }
}
