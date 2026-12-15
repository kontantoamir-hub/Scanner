"""
backfill_market_regime.py
==========================
يعبّئ حقل "market_regime" (وحقول تشخيصه في نموذج pro) بأثر رجعي للصفقات
التي فُتحت ضمن نطاق تاريخي محدد ولا تملك الحقل بعد، في:
  - الصفقات المفتوحة (open_positions.json) حتى لا تُغلق لاحقًا بلا نظام سوق،
  - السجل النشط للصفقات المغلقة (closed_trades.json)،
  - كل ملفات الأرشيف عبر سلسلة archive_gists_chain.json.

السلامة (هذا تعديل بأثر رجعي على حالة البوت، فالأحوط هو الافتراضي):
  - الوضع التجريبي (dry-run) هو الافتراضي: يعرض ما سيتغير ولا يكتب شيئًا.
  - الكتابة الفعلية تتطلب علمين معًا: --apply وتأكيدًا مكتوبًا حرفيًا
    --confirm "BACKFILL MARKET REGIME".
  - لا يُكتب فوق قيمة market_regime موجودة أبدًا، ولا يُمسّ أي حقل آخر:
    لا trade_id ولا أسباب الإغلاق (BE_EXIT / PROFIT_LOCK_EXIT) ولا غيرها،
    ولا تُحذف صفقات ولا يُعاد ترتيبها. إعادة التنفيذ آمنة (idempotent).
  - قبل كتابة أي Gist تُحفظ نسخة احتياطية من الملفات الأصلية داخل الـGist
    نفسه (backfill_market_regime_backup_*.json) وتُطبع بصمات SHA-256،
    ويُتحقق من نجاح النسخة قبل لمس البيانات.
  - قبل الحفظ يُعاد قراءة الـGist وتُدمج التعبئة في أحدث محتوى (بمعرف
    الصفقة الثابت trade_id أو بصمة المحتوى للقديمة بلا معرف)، فلا تمحو
    الكتابةُ تحديثًا متداخلًا من البوت الدوري. التشغيل عبر GitHub Actions
    يستخدم أيضًا مجموعة التزامن نفسها في scan.yml (market-scanner).
  - القراءة موحّدة مع scanner.py المصحح: المحتوى المقتطع يُجلب كاملًا من
    raw_url، والملف الفارغ/التالف/غير القائمة يوقف العمل برمز خروج فاشل
    صريح بدل معاملته كأنه فارغ والكتابة فوقه.
  - كل الأخطاء تُنقّى من الأسرار عبر scanner._redact_secrets قبل طباعتها،
    وأي فشل (جلب/قراءة/حفظ/تحقق) يرجع برمز خروج غير صفري.

مطابقة الحساب مع scanner.py المصحح:
  - REGIME_MODEL=legacy: تصنيف BTCUSDT على إطار السكانر وحده، بنفس طول
    نافذة التشغيل الحي (SCAN_LIMIT شمعة تُسقط منها الجارية).
  - REGIME_MODEL=pro (الافتراضي في scan.yml): نفس تصويت fetch_market_regime
    بأثر رجعي — primary بنافذة REGIME_FETCH_LIMIT، والإطاران الأعلى
    (HTF_MAP) بنافذة SCAN_LIMIT، وهيكل السوق، والتقلب — وبنفس دوال
    scanner.py نفسها (compute_market_regime / market_structure_vote /
    combine_regime_votes / regime_phase / volatility_regime)، وتُعبّأ
    الحقول نفسها التي يسجلها البوت الحي: market_regime وregime_score
    وregime_phase وregime_vol وregime_risk_mult.
  - الاستثناء الوحيد الموثّق: صوت اتساع السوق (breadth) يعتمد على لقطة
    السوق لحظة فتح الصفقة ولا يمكن إعادة بنائه تاريخيًا بصدق، فيُستبعد
    من التصويت (وهو سلوك combine_regime_votes نفسه عند غياب صوت)،
    وتُوسم الصفقة المعبّأة بـ market_regime_backfilled=true تمييزًا لها
    عن قيمة سجلها البوت حيًا. لا تُختلق قيمة اتساع.
  - تُستخدم آخر شموع مغلقة عند وقت فتح الصفقة أو قبله فقط (لا نظر للأمام)،
    وبنوافذ متصلة بلا فجوات؛ أي نقص/فجوة يعني ترك الصفقة كما هي وتقريرها.
  - الصفقة التي إطارها المسجل (interval) يخالف إطار السكانر الحالي تُترك
    وتُقرَّر، لأن نظامها حُسب أصلًا على إطار آخر. غياب interval في الصفقات
    القديمة يُعامل كإطار السكانر الحالي (افتراض موثّق).
  - opened_at بصيغة البوت '%Y-%m-%d %H:%M:%S' بتوقيت UTC (وقت GitHub
    Actions) ويُفسَّر كذلك دائمًا، لا بتوقيت الجهاز المحلي.

تشغيل:
    python3 backfill_market_regime.py                 # تجريبي (الافتراضي)
    python3 backfill_market_regime.py --dry-run
    python3 backfill_market_regime.py --apply --confirm "BACKFILL MARKET REGIME"
    python3 backfill_market_regime.py --from 2026-09-17 --until 2026-12-01

رموز الخروج: 0 نجاح | 2 استعمال/تأكيد | 3 إعداد/أسرار ناقصة |
4 جلب أو بيانات تالفة | 5 فشل حفظ/تحقق (قد يكون جزئيًا) |
6 تغيّر متداخل تعذّر دمجه — أعد التنفيذ.
"""

import argparse
import bisect
import datetime as dt
import hashlib
import json
import math
import re
import sys

import scanner  # دوال نظام السوق وقراءة/كتابة Gist الموحّدة والثوابت نفسها

CONFIRM_PHRASE = "BACKFILL MARKET REGIME"
DEFAULT_FROM = "2026-09-17"
VALID_REGIMES = {"trending_up", "ranging", "trending_down"}
# الحقول الوحيدة التي يجوز لهذه الأداة كتابتها، وفقط إن كانت غائبة/None.
ALLOWED_FIELDS = {
    "market_regime", "regime_score", "regime_phase", "regime_vol",
    "regime_risk_mult", "market_regime_backfilled",
}
BACKUP_PREFIX = "backfill_market_regime_backup_"
MAX_RANGE_DAYS = 3660          # حد أقصى لنطاق التعبئة (10 سنوات)
MAX_CANDLES_PER_INTERVAL = 250_000
MAX_PAGES_PER_INTERVAL = 300
MAX_FILE_BYTES = 10_000_000
MAX_TRADES_PER_FILE = 100_000
MAX_GIST_FILES = 298           # هامش قبل حد GitHub (300 ملف/Gist) للنسخة الاحتياطية
BACKUP_PART_BYTES = 900_000
EARLIEST_FROM = dt.datetime(2017, 1, 1, tzinfo=dt.timezone.utc)  # قبل إدراج BTCUSDT

EXIT_OK, EXIT_USAGE, EXIT_CONFIG, EXIT_DATA, EXIT_WRITE, EXIT_RACE = 0, 2, 3, 4, 5, 6


class BackfillError(Exception):
    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


def _mask(gist_id):
    """معرف Gist ليس سرًا، لكن لا داعي لنشره كاملًا في سجلات التشغيل."""
    text = str(gist_id or "")
    return f"{text[:4]}…{text[-4:]}" if len(text) > 10 else "…"


def _sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _now_utc():
    return dt.datetime.now(dt.timezone.utc)


# ---------------- تحليل المدخلات والتواريخ ----------------

def parse_bound(value, *, end_of_day=False):
    """يقبل YYYY-MM-DD أو 'YYYY-MM-DD HH:MM:SS' ويعيده واعيًا بـUTC."""
    text = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            parsed = dt.datetime.strptime(text, fmt)
            break
        except ValueError:
            continue
    else:
        raise BackfillError(f"تاريخ غير صالح: {value!r} (المتوقع YYYY-MM-DD)", EXIT_USAGE)
    if fmt == "%Y-%m-%d" and end_of_day:
        parsed += dt.timedelta(days=1)  # --until بتاريخ فقط يعني نهاية ذلك اليوم
    return parsed.replace(tzinfo=dt.timezone.utc)


def validate_range(from_dt, until_dt, now):
    if from_dt < EARLIEST_FROM:
        raise BackfillError("تاريخ البدء أقدم من بيانات BTCUSDT المتاحة", EXIT_USAGE)
    if from_dt >= until_dt:
        raise BackfillError("نطاق فارغ: البدء يجب أن يسبق الانتهاء", EXIT_USAGE)
    if from_dt > now:
        raise BackfillError("تاريخ البدء في المستقبل — لا صفقات لتعبئتها", EXIT_USAGE)
    if until_dt > now + dt.timedelta(days=2):  # يتسع ليوم شامل كامل
        raise BackfillError("تاريخ الانتهاء في المستقبل البعيد — حدّد نطاقًا واقعيًا", EXIT_USAGE)
    if (until_dt - from_dt).days > MAX_RANGE_DAYS:
        raise BackfillError(f"النطاق أوسع من الحد الآمن ({MAX_RANGE_DAYS} يوم) — ضيّقه", EXIT_USAGE)


def parse_opened_at(value):
    """opened_at بصيغة البوت بتوقيت UTC. أي صيغة أخرى تُرفض لا تُخمَّن."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return dt.datetime.strptime(text, fmt).replace(tzinfo=dt.timezone.utc)
        except ValueError:
            continue
    return None


# ---------------- جلب شموع BTC التاريخية والتحقق منها ----------------

def _interval_ms(interval):
    ms = scanner._interval_ms(interval)
    if not ms:
        raise BackfillError(f"إطار زمني غير معروف: {interval}", EXIT_CONFIG)
    return ms


def fetch_btc_history(interval, start_dt, end_dt, needed_candles):
    """
    شموع BTCUSDT مغلقة الصلاحية للاستعمال التاريخي، مرتّبة ومتحقق منها:
    أرقام منتهية موجبة، high>=low والإغلاق ضمنهما، أزمنة متزايدة بلا
    تكرار متعارض، وتقدّم مضمون في التصفح (لا حلقة لا نهائية).
    يرجع قائمة (open_ms, close_ms, close, high, low).
    """
    step = _interval_ms(interval)
    fetch_start = start_dt - dt.timedelta(milliseconds=step * (needed_candles + 1))
    start_ms, end_ms = int(fetch_start.timestamp() * 1000), int(end_dt.timestamp() * 1000)
    estimated = (end_ms - start_ms) // step + 1
    if estimated > MAX_CANDLES_PER_INTERVAL:
        raise BackfillError(
            f"النطاق على إطار {interval} يتطلب ~{estimated} شمعة فوق الحد الآمن "
            f"({MAX_CANDLES_PER_INTERVAL}) — ضيّق النطاق", EXIT_USAGE)

    by_open = {}
    cursor = start_ms
    for _page in range(MAX_PAGES_PER_INTERVAL):
        if cursor >= end_ms:
            break
        try:
            response = scanner._request_with_retry(
                f"{scanner.BASE_URL}/klines",
                params={"symbol": "BTCUSDT", "interval": interval,
                        "startTime": cursor, "endTime": end_ms, "limit": 1000})
            batch = response.json()
        except Exception as e:
            raise BackfillError(f"فشل جلب شموع BTCUSDT ({interval}): "
                                f"{scanner._safe_error(e)}", EXIT_DATA) from e
        if not isinstance(batch, list):
            raise BackfillError(f"رد شموع غير صالح على إطار {interval} (ليس قائمة)", EXIT_DATA)
        if not batch:
            break
        last_open = None
        for k in batch:
            candle = _validate_candle(k, interval, step)
            previous = by_open.get(candle[0])
            if previous is not None and previous != candle:
                raise BackfillError(f"شمعة متعارضة مكررة على إطار {interval}", EXIT_DATA)
            by_open[candle[0]] = candle
            last_open = candle[0]
        next_cursor = last_open + step
        if next_cursor <= cursor:
            raise BackfillError(f"تصفح الشموع لا يتقدم على إطار {interval} — توقف", EXIT_DATA)
        cursor = next_cursor
        if len(batch) < 1000:
            break
    else:
        raise BackfillError(f"تجاوز جلب الشموع حد الصفحات على إطار {interval}", EXIT_DATA)

    candles = [by_open[key] for key in sorted(by_open)]
    if len(candles) > MAX_CANDLES_PER_INTERVAL:
        raise BackfillError(f"شموع {interval} فوق الحد الآمن", EXIT_DATA)
    return candles


def _validate_candle(k, interval, step):
    try:
        if not isinstance(k, (list, tuple)) or len(k) < 7:
            raise ValueError("عنصر شمعة ناقص")
        open_ms, close_ms = int(k[0]), int(k[6])
        high, low, close = float(k[2]), float(k[3]), float(k[4])
    except (TypeError, ValueError) as e:
        raise BackfillError(f"شمعة تالفة على إطار {interval}", EXIT_DATA) from e
    if not all(math.isfinite(v) and v > 0 for v in (high, low, close)):
        raise BackfillError(f"أسعار شمعة غير صالحة على إطار {interval}", EXIT_DATA)
    if high < low or not (low <= close <= high):
        raise BackfillError(f"شمعة متناقضة (high/low/close) على إطار {interval}", EXIT_DATA)
    if close_ms < open_ms or close_ms - open_ms >= step:
        raise BackfillError(f"أزمنة شمعة غير صالحة على إطار {interval}", EXIT_DATA)
    return (open_ms, close_ms, close, high, low)


class CandleSeries:
    """سلسلة شموع إطار واحد مع بحث ثنائي عن آخر شمعة مغلقة عند وقت ما."""

    def __init__(self, interval, candles):
        self.interval = interval
        self.step = _interval_ms(interval)
        self.candles = candles
        self.close_times = [c[1] for c in candles]

    def window(self, target_ms, count):
        """
        آخر count شمعة مغلقة عند target_ms أو قبله، أو None إن نقص التاريخ
        أو وُجدت فجوة داخل النافذة أو كانت آخر شمعة أقدم من خطوة واحدة
        (بيانات ناقصة عند لحظة الفتح — لا نحسب على فراغ).
        """
        idx = bisect.bisect_right(self.close_times, target_ms) - 1
        if idx + 1 < count:
            return None
        if target_ms - self.candles[idx][1] > self.step:
            return None
        window = self.candles[idx + 1 - count: idx + 1]
        for prev, cur in zip(window, window[1:]):
            if cur[0] - prev[0] != self.step:
                return None  # فجوة داخل النافذة
        return window


def _series_arrays(window):
    return ([c[2] for c in window], [c[3] for c in window], [c[4] for c in window])


def regime_fields_at(series_by_interval, opened_dt):
    """
    حقول نظام السوق عند لحظة الفتح بنفس منطق scanner.fetch_market_regime
    الحي ونفس أطوال نوافذه، أو None إن تعذّر حساب موثوق.
    """
    target_ms = int(opened_dt.timestamp() * 1000)
    primary_interval = scanner.INTERVAL
    if scanner.REGIME_MODEL != "pro":
        count = scanner.SCAN_LIMIT - 1  # الحي يجلب SCAN_LIMIT ويسقط الجارية
        window = series_by_interval[primary_interval].window(target_ms, count)
        if window is None:
            return None
        label = scanner.compute_market_regime(*_series_arrays(window))
        if label not in VALID_REGIMES:
            return None
        return {"market_regime": label, "market_regime_backfilled": True}

    count = scanner.REGIME_FETCH_LIMIT - 1
    window = series_by_interval[primary_interval].window(target_ms, count)
    if window is None:
        return None
    closes, highs, lows = _series_arrays(window)
    primary_label = scanner.compute_market_regime(closes, highs, lows)
    if primary_label not in VALID_REGIMES:
        return None  # الحي يرجع None عندها أيضًا
    votes = {"primary": scanner._vote_from_label(primary_label)}
    htf1 = scanner.HTF_MAP.get(primary_interval)
    htf2 = scanner.HTF_MAP.get(htf1) if htf1 else None
    for key, tf in (("htf", htf1), ("htf2", htf2)):
        if not tf or tf not in series_by_interval:
            continue
        htf_window = series_by_interval[tf].window(target_ms, scanner.SCAN_LIMIT - 1)
        label = (scanner.compute_market_regime(*_series_arrays(htf_window))
                 if htf_window is not None else None)
        votes[key] = scanner._vote_from_label(label)  # الغائب يُستبعد من التصويت
    structure_vote, _info = scanner.market_structure_vote(highs, lows, closes)
    votes["structure"] = structure_vote
    votes["breadth"] = None  # لقطة لحظية لا تُبنى تاريخيًا — انظر رأس الملف
    score, label, _note = scanner.combine_regime_votes(votes)
    if label not in VALID_REGIMES or score is None:
        return None
    vol = scanner.volatility_regime(highs, lows, closes)
    vol_state = vol["state"] if vol else None
    return {
        "market_regime": label,
        "regime_score": round(score, 3),
        "regime_phase": scanner.regime_phase(label, votes),
        "regime_vol": vol_state,
        "regime_risk_mult": scanner.REGIME_RISK_MULT.get(vol_state, 1.0),
        "market_regime_backfilled": True,
    }


def needed_intervals():
    """(إطار -> عدد الشموع اللازمة قبل لحظة الفتح) بحسب النموذج الحالي."""
    if scanner.REGIME_MODEL != "pro":
        return {scanner.INTERVAL: scanner.SCAN_LIMIT - 1}
    needed = {scanner.INTERVAL: scanner.REGIME_FETCH_LIMIT - 1}
    htf1 = scanner.HTF_MAP.get(scanner.INTERVAL)
    htf2 = scanner.HTF_MAP.get(htf1) if htf1 else None
    for tf in (htf1, htf2):
        if tf:
            needed[tf] = scanner.SCAN_LIMIT - 1
    return needed


# ---------------- قراءة ملفات الحالة بأمان ----------------

def load_trade_file(files, filename):
    """
    (النص الأصلي الكامل, قائمة الصفقات) بالقراءة الموحدة في scanner
    (المقتطع من raw_url). الغائب يرجع (None, None)؛ الموجود الفارغ أو
    التالف أو غير القائمة أو بعناصر غير قواميس يوقف العمل — لا يُعامل
    كأنه فارغ فيُكتب فوق صفقات حقيقية.
    """
    if filename not in files:
        return None, None
    try:
        text = scanner._gist_read_file_text(files[filename], filename)
    except Exception as e:
        raise BackfillError(scanner._safe_error(e), EXIT_DATA) from e
    if len(text.encode("utf-8")) > MAX_FILE_BYTES:
        raise BackfillError(f"{filename}: حجم فوق الحد الآمن — لن يُلمس", EXIT_DATA)
    if not text.strip():
        raise BackfillError(f"{filename}: ملف موجود لكنه فارغ — لن يُكتب فوقه", EXIT_DATA)
    try:
        data = json.loads(text)
    except Exception as e:
        raise BackfillError(f"{filename}: محتوى JSON تالف — لن يُكتب فوقه: "
                            f"{scanner._safe_error(e)}", EXIT_DATA) from e
    if not isinstance(data, list) or any(not isinstance(t, dict) for t in data):
        raise BackfillError(f"{filename}: المحتوى ليس قائمة صفقات — لن يُكتب فوقه", EXIT_DATA)
    if len(data) > MAX_TRADES_PER_FILE:
        raise BackfillError(f"{filename}: عدد صفقات فوق الحد الآمن — لن يُلمس", EXIT_DATA)
    return text, data


_ARCHIVE_NAME = re.compile(r"^closed_trades_archive_\d+\.json$")


def target_filenames(files, *, is_main):
    """ملفات الصفقات المستهدفة فقط؛ أي ملف غريب ببادئة الأرشيف يُترك ويُبلَّغ."""
    names, ignored = [], []
    if is_main:
        for name in (scanner.POSITIONS_GIST_FILE, scanner.CLOSED_GIST_FILE):
            if name in files:
                names.append(name)
    for name in sorted(files):
        if name.startswith(scanner.ARCHIVE_PREFIX):
            if _ARCHIVE_NAME.match(name):
                names.append(name)
            else:
                ignored.append(name)
    return names, ignored


def fetch_gist_files(gist_id, *, is_main=False):
    """ملفات Gist أو خطأ صريح؛ القاموس الفارغ يعني معرفًا خاطئًا لا «لا عمل»."""
    try:
        files = (scanner._gist_get_all_files() if is_main
                 else scanner._gist_get_all_files_for(gist_id))
    except Exception as e:
        raise BackfillError(f"تعذّرت قراءة Gist {_mask(gist_id)}: "
                            f"{scanner._safe_error(e)}", EXIT_DATA) from e
    if not isinstance(files, dict) or not files:
        raise BackfillError(
            f"Gist {_mask(gist_id)} فارغ أو لا يمكن الوصول إليه — تحقق من المعرف "
            "والصلاحية؛ لن يُعامل كأنه بلا صفقات", EXIT_DATA)
    return files


# ---------------- خطة التعبئة والدمج ----------------

def trade_key(trade):
    """هوية ثابتة: trade_id إن وُجد، وإلا بصمة المحتوى دون حقول النظام."""
    trade_id = trade.get("trade_id")
    if isinstance(trade_id, str) and trade_id:
        return ("id", trade_id, trade.get("opened_at"), trade.get("symbol"))
    rest = {k: v for k, v in trade.items() if k not in ALLOWED_FIELDS}
    canonical = json.dumps(rest, ensure_ascii=False, sort_keys=True, default=str)
    return ("fp", hashlib.sha256(canonical.encode("utf-8")).hexdigest())


def plan_file(trades, series_by_interval, from_dt, until_dt, now, stats):
    """
    يرجع {trade_key: الحقول المعبّأة} دون تعديل trades نفسها.
    لا تُعبّأ إلا صفقة market_regime عندها غائب/None، وضمن النطاق،
    وبإطار مطابق، وبحساب موثوق عند لحظة فتحها.
    """
    fills = {}
    for trade in trades:
        stats["scanned"] += 1
        existing = trade.get("market_regime")
        if existing is not None:
            if existing in VALID_REGIMES:
                stats["already"] += 1
            else:
                stats["skipped_invalid_existing"] += 1  # لا نكتب فوق قيمة غريبة
            continue
        opened = parse_opened_at(trade.get("opened_at"))
        if opened is None:
            stats["skipped_bad_opened_at"] += 1
            continue
        if opened < from_dt:
            stats["skipped_before_from"] += 1
            continue
        if opened >= until_dt:
            stats["skipped_after_until"] += 1
            continue
        if opened > now + dt.timedelta(minutes=5):
            stats["skipped_future"] += 1
            continue
        interval = trade.get("interval")
        if interval is not None and interval != scanner.INTERVAL:
            stats["skipped_interval_mismatch"] += 1
            continue
        fields = regime_fields_at(series_by_interval, opened)
        if fields is None:
            stats["skipped_no_data"] += 1
            continue
        # لا نكتب إلا الحقول الغائبة/None فعلًا في هذه الصفقة
        fields = {k: v for k, v in fields.items() if trade.get(k) is None}
        if "market_regime" not in fields:
            stats["skipped_no_data"] += 1
            continue
        fills[trade_key(trade)] = fields
        stats["planned"] += 1
    return fills


def apply_fills(trades, fills):
    """
    نسخة جديدة من trades معبّأة من fills، بلا حذف/إعادة ترتيب/مسّ حقل
    آخر. صفقة صارت معبّأة في المحتوى الأحدث تُترك كما هي (لا كتابة فوقها).
    يرجع (القائمة الجديدة, عدد ما عُبّئ فعلًا).
    """
    out, applied = [], 0
    for trade in trades:
        fields = fills.get(trade_key(trade))
        if fields and trade.get("market_regime") is None:
            merged = dict(trade)
            for key, value in fields.items():
                if merged.get(key) is None:
                    merged[key] = value
            if merged != trade:
                applied += 1
            out.append(merged)
        else:
            out.append(trade)
    return out, applied


def verify_only_allowed_changes(before, after):
    """حارس أخير قبل الكتابة: نفس العدد والترتيب والهويات، والفرق في الحقول المسموحة فقط."""
    if len(before) != len(after):
        raise BackfillError("تغيّر عدد الصفقات أثناء التخطيط — أُوقفت الكتابة", EXIT_WRITE)
    for old, new in zip(before, after):
        if trade_key(old) != trade_key(new):
            raise BackfillError("تغيّرت هوية/ترتيب صفقة أثناء التخطيط — أُوقفت الكتابة", EXIT_WRITE)
        for key in set(old) | set(new):
            if key not in ALLOWED_FIELDS and old.get(key) != new.get(key):
                raise BackfillError(f"حقل غير مسموح تغيّر ({key}) — أُوقفت الكتابة", EXIT_WRITE)
            if key in ALLOWED_FIELDS and old.get(key) is not None and old.get(key) != new.get(key):
                raise BackfillError(f"قيمة موجودة في {key} كانت ستُكتب فوقها — أُوقفت الكتابة",
                                    EXIT_WRITE)


def serialize(trades):
    return json.dumps(trades, ensure_ascii=False, separators=(",", ":"))


# ---------------- النسخة الاحتياطية والكتابة المتحقق منها ----------------

def backup_parts(gist_id, originals, stamp):
    """أجزاء نسخة احتياطية (اسم -> نص) لا يتجاوز كل جزء حدًا آمنًا تقريبًا."""
    parts, current, current_size = [], {}, 0
    for name in sorted(originals):
        text = originals[name]
        size = len(text.encode("utf-8"))
        if current and current_size + size > BACKUP_PART_BYTES:
            parts.append(current)
            current, current_size = {}, 0
        current[name] = {"sha256": _sha256_text(text), "content": text}
        current_size += size
    if current:
        parts.append(current)
    out = {}
    for i, files in enumerate(parts, 1):
        suffix = f"_part{i:02d}" if len(parts) > 1 else ""
        payload = {
            "tool": "backfill_market_regime.py",
            "created_at_utc": stamp,
            "gist": _mask(gist_id),
            "note": "المحتوى الأصلي قبل تعبئة market_regime — للاستعادة اليدوية عند الحاجة",
            "files": files,
        }
        out[f"{BACKUP_PREFIX}{stamp.replace(':', '').replace('-', '')}{suffix}.json"] = \
            json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return out


def patch_checked(files, gist_id, what):
    """حفظ Gist مع فحص نتيجة scanner._gist_patch_files (الأصلية كانت تتجاهلها)."""
    try:
        ok = scanner._gist_patch_files(files, gist_id=gist_id)
    except Exception as e:
        raise BackfillError(f"فشل حفظ {what} في Gist {_mask(gist_id)}: "
                            f"{scanner._safe_error(e)}", EXIT_WRITE) from e
    if not ok:
        raise BackfillError(f"فشل حفظ {what} في Gist {_mask(gist_id)} — "
                            "إعادة التنفيذ آمنة وستكمل ما تبقى", EXIT_WRITE)


def write_gist(gist_id, planned_fills, *, is_main, stamp):
    """
    يكتب تعبئة Gist واحد بأمان: إعادة قراءة أحدث محتوى ودمج التعبئة فيه،
    نسخة احتياطية متحقق منها أولًا، حفظ واحد، ثم إعادة قراءة للتحقق.
    يرجع عدد الصفقات المعبّأة فعلًا.
    """
    for _attempt in range(3):
        files = fetch_gist_files(gist_id, is_main=is_main)
        if len(files) >= MAX_GIST_FILES:
            raise BackfillError(
                f"Gist {_mask(gist_id)} قارب حد الملفات ({len(files)}) — "
                "لا مكان آمنًا للنسخة الاحتياطية؛ لن يُكتب", EXIT_WRITE)
        intended, originals, total_applied = {}, {}, 0
        for filename, fills in planned_fills.items():
            text, trades = load_trade_file(files, filename)
            if text is None:
                raise BackfillError(
                    f"{filename} اختفى من Gist {_mask(gist_id)} أثناء العمل "
                    "(كتابة متداخلة؟) — أعد التنفيذ", EXIT_RACE)
            merged, applied = apply_fills(trades, fills)
            if applied:
                verify_only_allowed_changes(trades, merged)
                intended[filename] = serialize(merged)
                originals[filename] = text
                total_applied += applied
        if not intended:
            print(f"   • Gist {_mask(gist_id)}: لا شيء متبقٍّ للكتابة (مُعبّأ أصلًا)")
            return 0
        for name, text in sorted(originals.items()):
            print(f"   • {name}: بصمة الأصل sha256={_sha256_text(text)[:16]}… "
                  f"-> الجديد sha256={_sha256_text(intended[name])[:16]}…")
        backups = backup_parts(gist_id, originals, stamp)
        patch_checked(backups, gist_id, "النسخة الاحتياطية")
        # التحقق من النسخة الاحتياطية قبل لمس البيانات
        check_files = fetch_gist_files(gist_id, is_main=is_main)
        for name, text in backups.items():
            saved_text, _ = (None, None)
            if name in check_files:
                saved_text = scanner._gist_read_file_text(check_files[name], name)
            if saved_text != text:
                raise BackfillError(
                    f"تعذّر التحقق من النسخة الاحتياطية {name} — لن تُكتب البيانات",
                    EXIT_WRITE)
        print(f"   • نسخة احتياطية محفوظة ومتحقق منها: {', '.join(sorted(backups))}")
        # كشف كتابة متداخلة حدثت أثناء النسخ الاحتياطي: إن تغيّر أي ملف
        # مستهدف عن الأصل الذي سنكتب فوقه، نعيد الدمج على الأحدث بدل محوه.
        raced = False
        for filename, text in originals.items():
            fresh_text, _trades = load_trade_file(check_files, filename)
            if fresh_text != text:
                raced = True
                break
        if raced:
            print(f"   • رُصد تغيّر متداخل في Gist {_mask(gist_id)} — إعادة الدمج على الأحدث")
            continue
        patch_checked(intended, gist_id, "تعبئة market_regime")
        verify_files = fetch_gist_files(gist_id, is_main=is_main)
        for filename, text in intended.items():
            saved_text, _trades = load_trade_file(verify_files, filename)
            if saved_text != text:
                raise BackfillError(
                    f"حفظ {filename} في Gist {_mask(gist_id)} لم يطابق المقصود عند "
                    "إعادة القراءة — تحقق يدويًا؛ إعادة التنفيذ آمنة", EXIT_WRITE)
        print(f"   • Gist {_mask(gist_id)}: عُبّئت {total_applied} صفقة وتُحقق من الحفظ")
        return total_applied
    raise BackfillError(
        f"Gist {_mask(gist_id)} يتغير باستمرار (كتابة متداخلة) — أُوقفت كتابته؛ "
        "أعد التنفيذ في وقت لا يعمل فيه البوت", EXIT_RACE)


# ---------------- التشغيل الرئيسي ----------------

def collect_plan(series_by_interval, from_dt, until_dt, now):
    """
    خطة كاملة دون أي كتابة: {gist_id: {filename: fills}} وإحصاءات.
    أي ملف تالف في أي Gist يوقف الخطة كلها قبل أي كتابة.
    """
    main_files = fetch_gist_files(scanner.GIST_ID, is_main=True)
    try:
        chain = scanner._read_archive_chain(main_files)
    except Exception as e:
        raise BackfillError(scanner._safe_error(e), EXIT_DATA) from e
    # إزالة تكرار السلسلة مع الحفاظ على الترتيب (تكرارها كان يعيد فحص/كتابة الـGist)
    seen, unique_chain = set(), []
    for gist_id in chain:
        if gist_id not in seen:
            seen.add(gist_id)
            unique_chain.append(gist_id)

    stats = {key: 0 for key in (
        "scanned", "already", "planned", "skipped_before_from", "skipped_after_until",
        "skipped_bad_opened_at", "skipped_future", "skipped_interval_mismatch",
        "skipped_invalid_existing", "skipped_no_data")}
    plan, file_reports = {}, []
    gists = [(scanner.GIST_ID, main_files, True)]
    for gist_id in unique_chain:
        if gist_id != scanner.GIST_ID:
            gists.append((gist_id, fetch_gist_files(gist_id), False))

    any_target = False
    for gist_id, files, is_main in gists:
        names, ignored = target_filenames(files, is_main=is_main)
        for name in ignored:
            print(f"⚠️ ملف ببادئة الأرشيف لكن باسم غير متوقع تُرك كما هو: {name}")
        if not names:
            print(f"⚠️ Gist {_mask(gist_id)} بلا ملفات صفقات مستهدفة")
            continue
        any_target = True
        for filename in names:
            _text, trades = load_trade_file(files, filename)
            fills = plan_file(trades, series_by_interval, from_dt, until_dt, now, stats)
            file_reports.append((gist_id, filename, len(trades), len(fills),
                                 _sha256_text(_text)[:16]))
            if fills:
                plan.setdefault(gist_id, {})[filename] = fills
    if not any_target:
        raise BackfillError(
            "لا ملفات صفقات في الـGist الرئيسي ولا الأرشيف — غالبًا GIST_ID خاطئ؛ "
            "لن يُعامل كنجاح فارغ", EXIT_DATA)
    return plan, stats, file_reports


def run(args):
    now = _now_utc()
    from_dt = parse_bound(args.from_date)
    until_dt = parse_bound(args.until_date, end_of_day=True) if args.until_date else now
    validate_range(from_dt, until_dt, now)
    if not scanner.GIST_TOKEN or not scanner.GIST_ID:
        raise BackfillError("GIST_TOKEN أو GIST_ID غير موجودين — توقف قبل أي عمل", EXIT_CONFIG)
    min_candles = scanner.MARKET_REGIME_EMA_PERIOD + scanner.MARKET_REGIME_SLOPE_LOOKBACK + 1
    for name, value in (("SCAN_LIMIT", scanner.SCAN_LIMIT),
                        ("REGIME_FETCH_LIMIT", scanner.REGIME_FETCH_LIMIT)):
        if not isinstance(value, int) or value - 1 < min_candles:
            raise BackfillError(f"{name}={value} أصغر من نافذة حساب النظام الدنيا", EXIT_CONFIG)

    mode = "تنفيذ فعلي" if args.apply else "تجريبي (dry-run، بلا أي كتابة)"
    print(f"🔎 تعبئة market_regime بأثر رجعي | {mode} | النموذج={scanner.REGIME_MODEL} "
          f"| الإطار={scanner.INTERVAL} | من {from_dt:%Y-%m-%d %H:%M} UTC "
          f"إلى {until_dt:%Y-%m-%d %H:%M} UTC")
    if scanner.REGIME_MODEL == "pro":
        print("ℹ️ صوت اتساع السوق (breadth) لا يُبنى تاريخيًا فيُستبعد من التصويت، "
              "وتُوسم الصفقات المعبّأة بـ market_regime_backfilled=true")

    series = {}
    for interval, needed in needed_intervals().items():
        candles = fetch_btc_history(interval, from_dt, until_dt, needed)
        series[interval] = CandleSeries(interval, candles)
        print(f"📥 BTCUSDT {interval}: {len(candles)} شمعة تاريخية متحقق منها")
        if len(candles) < needed:
            raise BackfillError(
                f"شموع BTCUSDT على {interval} غير كافية ({len(candles)} < {needed}) — توقف",
                EXIT_DATA)

    plan, stats, reports = collect_plan(series, from_dt, until_dt, now)
    for gist_id, filename, count, planned, fingerprint in reports:
        print(f"📋 Gist {_mask(gist_id)} / {filename}: {count} صفقة | "
              f"ستُعبّأ {planned} | بصمة الحالي sha256={fingerprint}…")
    print(f"📊 فُحصت {stats['scanned']} | معبّأة أصلًا {stats['already']} | "
          f"ستُعبّأ {stats['planned']} | قبل النطاق {stats['skipped_before_from']} | "
          f"بعد النطاق {stats['skipped_after_until']} | وقت فتح تالف "
          f"{stats['skipped_bad_opened_at']} | مستقبلي {stats['skipped_future']} | "
          f"إطار مخالف {stats['skipped_interval_mismatch']} | قيمة موجودة غريبة "
          f"{stats['skipped_invalid_existing']} | بيانات شموع ناقصة {stats['skipped_no_data']}")

    if not args.apply:
        print("🧪 وضع تجريبي: لم يُكتب أي شيء. للتنفيذ الفعلي أعد التشغيل بـ "
              f'--apply --confirm "{CONFIRM_PHRASE}"')
        return EXIT_OK
    if not plan:
        print("✅ لا شيء لتعبئته — الحالة مكتملة أصلًا، ولم يُكتب شيء.")
        return EXIT_OK

    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    applied_total, failures = 0, []
    # الأرشيفات أولًا والرئيسي أخيرًا؛ فشل جزئي يُقرَّر صراحة وإعادة
    # التنفيذ تكمل الباقي دون تكرار ما عُبّئ.
    ordered = sorted(plan, key=lambda gid: gid == scanner.GIST_ID)
    for gist_id in ordered:
        try:
            applied_total += write_gist(gist_id, plan[gist_id],
                                        is_main=(gist_id == scanner.GIST_ID), stamp=stamp)
        except BackfillError as e:
            failures.append(e)
            print(f"❌ {scanner._redact_secrets(e)}")
    if failures:
        print(f"⚠️ اكتمل جزئيًا: عُبّئت {applied_total} صفقة وفشل {len(failures)} Gist — "
              "أعد التنفيذ لإكمال الباقي (آمن، لا تكرار)")
        return failures[0].code
    print(f"✅ انتهى: عُبّئت {applied_total} صفقة، مع نسخ احتياطية داخل كل Gist عُدّل.")
    return EXIT_OK


def build_parser():
    parser = argparse.ArgumentParser(
        description="تعبئة market_regime بأثر رجعي (تجريبي افتراضيًا)")
    parser.add_argument("--dry-run", action="store_true",
                        help="عرض ما سيتغير دون كتابة (وهو الافتراضي أصلًا)")
    parser.add_argument("--apply", action="store_true",
                        help="تنفيذ فعلي — يتطلب --confirm بالتأكيد المكتوب الحرفي")
    parser.add_argument("--confirm", default="",
                        help=f'للكتابة الفعلية يجب أن يكون حرفيًا: "{CONFIRM_PHRASE}"')
    parser.add_argument("--from", dest="from_date", default=DEFAULT_FROM,
                        help=f"بدء النطاق YYYY-MM-DD بتوقيت UTC (افتراضي {DEFAULT_FROM})")
    parser.add_argument("--until", dest="until_date", default="",
                        help="نهاية النطاق YYYY-MM-DD بتوقيت UTC شاملة ذلك اليوم (افتراضي الآن)")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.apply and args.dry_run:
        print("❌ --apply و--dry-run متناقضان — اختر واحدًا", file=sys.stderr)
        return EXIT_USAGE
    if args.apply and args.confirm != CONFIRM_PHRASE:
        print(f'❌ الكتابة الفعلية تتطلب تأكيدًا مكتوبًا حرفيًا: '
              f'--confirm "{CONFIRM_PHRASE}" — لم يُكتب شيء', file=sys.stderr)
        return EXIT_USAGE
    if not args.apply and args.confirm:
        print("❌ --confirm بلا --apply لا معنى له — لم يُكتب شيء", file=sys.stderr)
        return EXIT_USAGE
    try:
        return run(args)
    except BackfillError as e:
        print(f"❌ {scanner._redact_secrets(e)}", file=sys.stderr)
        return e.code
    except KeyboardInterrupt:
        print("❌ أُوقف يدويًا — إعادة التنفيذ آمنة", file=sys.stderr)
        return 130
    except Exception as e:  # لا traceback خامًا قد يحمل أسرارًا، ولا نجاح صامت
        print(f"❌ خطأ غير متوقع: {scanner._safe_error(e)}", file=sys.stderr)
        return EXIT_DATA


if __name__ == "__main__":
    sys.exit(main())
