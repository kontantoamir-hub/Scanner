"""
محاكي أرباح — يحاكي التداول الواقعي: رأس مال إجمالي مقسوم على عدد صفقات متزامنة أقصى
(افتراضيًا 5). أي إشارة جديدة تجيك وكل الشرائح مشغولة تُتجاهل لحد ما تتحرر شريحة
(صفقة موجودة توصل هدفها أو وقف خسارتها)، تمامًا متل واقع التداول الفعلي بمبلغ محدود.

يجمع الصفقات من السجل النشط (closed_trades.json) + كل ملفات الأرشيف المرقّمة
(closed_trades_archive_0001.json, 0002.json, ...) — سواء كانت داخل نفس الـGist الرئيسي،
أو موزّعة على Gists أرشيف منفصلة يتتبعها scanner.py عبر archive_gists_chain.json — عشان
فترات (--days) أطول من عمر السجل النشط الحالي، أو تمتد لأبعد من أول rotation للأرشيف،
تُحتسب بشكل كامل وصحيح.

تحديث (طريقة قراءة البيانات — إصلاح تجمّد التاريخ): كان هذا الملف يقرأ عبر رابط GIST_RAW_URL
ثابت (raw.githubusercontent.com/.../raw/<commit-sha>/closed_trades.json). المشكلة أن رابط
"Raw" المنسوخ من صفحة الـGist يتضمّن غالبًا SHA لتلك اللحظة بالضبط، وهذا النوع من الروابط
لا يتحدّث أبدًا حتى لو تغيّر محتوى الملف بالـGist لاحقًا — يبقى مجمّدًا على تلك اللقطة الزمنية
للأبد (وهذا سبب تجمّد أحدث closed_at على تاريخ معيّن رغم استمرار تسجيل صفقات جديدة فعليًا).
كمان هذه الطريقة لم تكن تتتبع archive_gists_chain.json إطلاقًا، فكانت تفترض أن كل الأرشيف
موجود بنفس الـGist وتُضيّع أي جزء منه انتقل لـGist أرشيف منفصل بعد rotation.
الحل: الملف الآن يقرأ عبر GitHub API مباشرة بمعرف الـGist (GIST_ID + GIST_TOKEN) ويتتبع سلسلة
الأرشيف بالضبط بنفس منطق load_closed_trades في trade_stats.py — نفس Secrets، ونفس السلوك
دائمًا يجيب أحدث نسخة فعلية من البيانات بدل نسخة مجمّدة.

مهم — معيار نافذة الفترة (--days):
الفلترة تتم على أساس تاريخ **الإغلاق** (closed_at) وليس تاريخ الدخول (opened_at).
السبب: نافذة "آخر N يوم" المطلوبة تجاوب على سؤال "شو صار برأس مالي بآخر N يوم؟" —
وهذا يتحدد بالصفقات التي *تحقق ربحها/خسارتها فعليًا* (أي أُغلقت) خلال هذه الفترة، بغض
النظر عن كونها فُتحت قبلها بفترة أطول (لو مدة الاحتفاظ المتوسطة بالصفقات أطول من N يوم،
فلترة حسب opened_at بدل closed_at تستبعد كل الصفقات القريبة وتظهر نتيجة "لا يوجد صفقات"
بشكل خاطئ حتى لو أُغلقت عشرات الصفقات فعليًا خلال الفترة). يمكن الرجوع للسلوك القديم
(الفلترة حسب opened_at) عبر --window-by opened لو احتجت ذلك لأي سبب.

نقطة بداية ثابتة (--since) بدل الرجوع N يوم للخلف من الآن:
لو عملت Reset كامل للبوت (بدء حساب من الصفر من لحظة معينة)، الرجوع "N يوم للخلف من الآن"
مو المنطق الصح لأنو ممكن يرجع لفترة قبل الـ Reset أصلاً. --since يحل هذا: تعطيه تاريخ/وقت
لحظة الـ Reset، ويصير هو نقطة البداية الثابتة بدل "الآن - days". فيه وضعين عبر --since-mode:
  - open   (افتراضي): من لحظة الـ Reset لحد الآن، بدون أي سقف زمني (--days تُتجاهل كنافذة).
  - capped: نافذة ثابتة = [لحظة الـ Reset, لحظة الـ Reset + --days يوم]، حتى لو تجاوز
            الوقت الحالي هذا السقف (يعني ما بتستمر بالتوسع بعد ما تخلص أيام الـ N).

المتغيرات المطلوبة (نفس Secrets المستخدمة في scanner.py وtrade_stats.py):
  GIST_TOKEN, GIST_ID
اختياري لإرسال النتيجة عبر تيليجرام بدل الطباعة فقط:
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID

الاستخدام (--amount هنا = رأس المال الإجمالي وليس لكل صفقة):
    python trade_simulator.py --days 10 --amount 400
    python trade_simulator.py --since "2026-09-17 22:00:00" --amount 400
    python trade_simulator.py --since "2026-09-17 22:00:00" --since-mode capped --days 10 --amount 400

عدد الصفقات المتزامنة قابل للتعديل عبر متغير بيئة اختياري TRADE_MAX_CONCURRENT
(افتراضي 5) بدون الحاجة لتعديل ملف الـworkflow.

ضمانات القراءة والحساب (الأحوط):
- المحتوى المقتطع يُجلب كاملًا من raw_url مع التحقق من الحجم؛ ملف تالف أو
  مقتطع تعذّرت قراءته الكاملة أو سلسلة أرشيف تالفة أو Gist أرشيف تعذّر جلبه
  يوقف المحاكاة كلها برمز فاشل ولا تُرسل نتيجة فوق بيانات ناقصة (سابقًا كان
  الجزء التالف يُستبدل بقائمة فارغة بصمت أو يُكتفى بتحذير داخل النتيجة).
- لا احتساب مزدوج: تُزال النسخ المكررة بمعرف trade_id الثابت إن وُجد،
  وإلا ببصمة المحتوى الكاملة، فلا تحجز نسخة مكررة شريحة رأس مال ثانية.
- لا نظر للمستقبل: صفقة إغلاقها أو فتحها بعد لحظة التشغيل، أو إغلاقها قبل
  فتحها، تُستبعد وتُعدّ في التشخيص بدل أن تدخل النتيجة.
- أسباب الإغلاق تُعرض بالعربية بما فيها BE_EXIT (إغلاق عند التعادل)
  وPROFIT_LOCK_EXIT (إغلاق عند وقف قفل الربح).
- أخطاء الإرسال والجلب تُنقّى من الأسرار قبل طباعتها.

رموز الخروج: 0 نجاح، 1 فشل بيانات/إرسال، 2 إعداد أو مدخلات غير صالحة.
"""

import hashlib
import math
import os
import json
import re
import sys
import argparse
import datetime as dt
import urllib.parse
import urllib.request
import urllib.error
import requests

from pnl import net_pnl_pct

GIST_TOKEN = os.environ.get("GIST_TOKEN")
GIST_ID = os.environ.get("GIST_ID")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

def _env_float(name, default, lo, hi):
    """إعداد بيئة رقمي آمن: فاسد/غير منتهٍ/خارج المجال يعود للافتراضي مع
    تحذير، بدل انهيار الاستيراد أو عمولة سالبة تشوّه النتيجة بصمت."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = None
    if value is None or not math.isfinite(value) or not (lo <= value < hi):
        print(f"⚠️ {name}={raw!r} غير صالح — يُستخدم الافتراضي {default}")
        return default
    return value


def _env_int(name, default, lo, hi):
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw, 10)
    except (TypeError, ValueError):
        value = None
    if value is None or not (lo <= value <= hi):
        print(f"⚠️ {name}={raw!r} غير صالح — يُستخدم الافتراضي {default}")
        return default
    return value


# عمولة كل جهة %؛ المجموع الافتراضي 0.2 يطابق TRADING_FEE_PCT في القلب وpnl.py
FEE_PCT_PER_SIDE = _env_float("TRADE_FEE_PCT", 0.1, 0, 50)
MAX_CONCURRENT = _env_int("TRADE_MAX_CONCURRENT", 5, 1, 1000)

TYPE_LABELS = {"official": "رسمية", "early": "مبكرة", "breakout": "انفجار", "experimental": "تجريبية"}

REASON_LABELS = {
    "TP1": "هدف أول (TP1)",
    "TP2": "هدف ثانٍ (TP2)",
    "SL": "وقف خسارة (SL)",
    "SL_TRAIL": "وقف متتبّع بعد الجزئي (SL_TRAIL)",
    "BE_EXIT": "إغلاق عند التعادل (BE_EXIT)",
    "PROFIT_LOCK_EXIT": "إغلاق عند وقف قفل الربح (PROFIT_LOCK_EXIT)",
    "REGIME_EXIT": "خروج احترازي لانقلاب السوق (REGIME_EXIT)",
    "REVERSAL_EXIT": "خروج لحارس الانعكاس (REVERSAL_EXIT)",
    "EXPIRED": "انتهاء صلاحية المراقبة (EXPIRED)",
}

TP_TARGET_INDEX = {"tp1": 0, "tp2": 1, "tp3": 2}

ACTIVE_GIST_FILE = "closed_trades.json"           # السجل النشط: أحدث الصفقات فقط
ARCHIVE_PREFIX = "closed_trades_archive_"          # ملفات الأرشيف المرقّمة
ARCHIVE_CHAIN_FILE = "archive_gists_chain.json"    # قائمة معرّفات كل Gists الأرشيف عبر الوقت (نفس اسم الحقل بscanner.py)
_ARCHIVE_NAME_RE = re.compile(r"^" + re.escape(ARCHIVE_PREFIX) + r"\d+\.json$")


class SimulatorDataError(Exception):
    """بيانات موجودة لكن لا يمكن قراءتها كاملة وسليمة — لا محاكاة فوقها."""


def _redact_secrets(value):
    """يحجب قيم الأسرار المعروفة وأنماطها من أي نص قبل طباعته (نفس منطق القلب)."""
    text = "" if value is None else str(value)
    secret_values = set()
    for name, secret in os.environ.items():
        if secret and len(secret) >= 8 and re.search(
                r"(TOKEN|SECRET|PASSWORD|PASSWD|API[_-]?KEY|AUTHORIZATION|PRIVATE[_-]?KEY)",
                name, re.IGNORECASE):
            secret_values.add(secret)
    for secret in sorted(secret_values, key=len, reverse=True):
        text = text.replace(secret, "[محجوب]")
    text = re.sub(r"(api\.telegram\.org/bot)[^/\s'\"]+", r"\1[محجوب]", text)
    text = re.sub(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b", "[محجوب]", text)
    text = re.sub(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b",
                  "[محجوب]", text)
    text = re.sub(r"(?i)\b(authorization\s*[:=]\s*(?:token|bearer)?\s*)[^\s,;'\"]+",
                  r"\1[محجوب]", text)
    return text


def _safe_error(exc):
    return f"{type(exc).__name__}: {_redact_secrets(exc)}"


def _gist_headers():
    return {"Authorization": f"token {GIST_TOKEN}", "Accept": "application/vnd.github+json"}


def _fetch_gist_files(gist_id):
    """يجلب قاموس ملفات أي Gist (الرئيسي أو أي Gist أرشيف منفصل) عبر رقم معرّفه.
    رد بلا قاموس ملفات صالح خطأ صريح، لا قاموس فارغ يتنكّر في صورة «لا بيانات»."""
    r = requests.get(f"https://api.github.com/gists/{gist_id}", headers=_gist_headers(), timeout=15)
    r.raise_for_status()
    files = r.json().get("files")
    if not isinstance(files, dict) or not files:
        raise SimulatorDataError(f"رد Gist {gist_id} بلا قاموس ملفات صالح")
    return files


def _read_file_text(file_entry, filename):
    """المحتوى الكامل لملف Gist: المقتطع أو الناقص عن الحجم المعلن يُجلب من
    raw_url بترويسة التفويض ويُتحقق من حجمه. أي تعذّر يرفع SimulatorDataError؛
    لا رجوع للمحتوى الجزئي أبدًا (كان يُحلَّل فيفشل فيُستبدل بقائمة فارغة)."""
    if not isinstance(file_entry, dict):
        raise SimulatorDataError(f"{filename}: بيانات الملف غير صالحة")
    content = file_entry.get("content")
    size = file_entry.get("size") or 0
    if not isinstance(size, (int, float)) or isinstance(size, bool) or size < 0:
        size = 0
    if not file_entry.get("truncated") and isinstance(content, str):
        if size == 0 or len(content.encode("utf-8")) >= size:
            return content
    if not file_entry.get("truncated") and content is None and size == 0:
        return ""
    raw_url = file_entry.get("raw_url")
    if not raw_url:
        raise SimulatorDataError(f"{filename}: المحتوى مقتطع/غير صالح ولا يوجد raw_url")
    try:
        rr = requests.get(raw_url, headers=_gist_headers(), timeout=30)
        rr.raise_for_status()
        rr.encoding = "utf-8"
        text = rr.text
    except Exception as e:
        raise SimulatorDataError(
            f"{filename}: فشلت القراءة الكاملة من raw_url: {_safe_error(e)}") from e
    if size and len(text.encode("utf-8")) < size:
        raise SimulatorDataError(f"{filename}: المحتوى المجلوب من raw_url أقصر من الحجم المعلن")
    return text


def _read_json_file(file_entry, filename):
    """يقرأ ملف JSON كاملًا (مع معالجة الاقتطاع) ويحلّله. الفارغ أو التالف
    يرفع SimulatorDataError ولا يرجع [] صامتة تُنقص المحاكاة دون علم أحد."""
    content = _read_file_text(file_entry, filename)
    if not content.strip():
        raise SimulatorDataError(f"{filename}: الملف موجود لكنه فارغ — لن يُعامل كأنه غير موجود")
    try:
        return json.loads(content)
    except Exception as e:
        raise SimulatorDataError(f"{filename}: محتوى JSON تالف: {_safe_error(e)}") from e


def _read_trade_list(file_entry, filename):
    data = _read_json_file(file_entry, filename)
    if not isinstance(data, list) or any(not isinstance(t, dict) for t in data):
        raise SimulatorDataError(f"{filename}: المحتوى ليس قائمة صفقات صالحة")
    return data


def _archive_trades_from_files(files):
    """يستخرج كل صفقات ملفات الأرشيف (closed_trades_archive_NNNN.json) من قاموس ملفات Gist واحد."""
    out = []
    archive_names = sorted(fn for fn in files if _ARCHIVE_NAME_RE.match(fn))
    for name in archive_names:
        out.extend(_read_trade_list(files[name], name))
    return out, len(archive_names)


def fetch_all_trades():
    """يجمع السجل النشط (closed_trades.json بالـGist الرئيسي) مع كل ملفات الأرشيف — سواء
    كانت داخل نفس الـGist الرئيسي، أو موزّعة على Gists أرشيف منفصلة يتتبعها scanner.py عبر
    archive_gists_chain.json — بنفس المنطق تمامًا المستخدم في load_closed_trades داخل
    trade_stats.py، بدل الاعتماد على رابط raw ثابت قد يتجمّد على لقطة زمنية قديمة."""
    if not GIST_TOKEN or not GIST_ID:
        raise SimulatorDataError("GIST_TOKEN أو GIST_ID غير موجودين في متغيرات البيئة (secrets).")

    all_trades = []
    archives_found = 0

    try:
        main_files = _fetch_gist_files(GIST_ID)
    except SimulatorDataError:
        raise
    except Exception as e:
        raise SimulatorDataError(f"تعذّر جلب الـGist الرئيسي: {_safe_error(e)}") from e

    # اقرأ سلسلة الـGists الأرشيفية بالقراءة الكاملة نفسها (كانت تُقرأ من
    # content مباشرة فتضيع عند الاقتطاع) — نفس الملف الذي يكتبه scanner.py.
    # موجودة تالفة/ليست قائمة معرفات: إيقاف صريح؛ غائبة مع أرشيفات في
    # الرئيسي: يُدرج الرئيسي كي لا تُهمل.
    if ARCHIVE_CHAIN_FILE in main_files:
        chain = _read_json_file(main_files[ARCHIVE_CHAIN_FILE], ARCHIVE_CHAIN_FILE)
        if not isinstance(chain, list) or any(
                not isinstance(g, str) or not g for g in chain):
            raise SimulatorDataError(
                f"{ARCHIVE_CHAIN_FILE}: ليست قائمة معرفات نصية صالحة")
    elif any(_ARCHIVE_NAME_RE.match(fn) for fn in main_files):
        chain = [GIST_ID]
    else:
        chain = []

    seen_gist_ids = set()

    # اجمع أرشيف كل Gist مذكور بالسلسلة (الأقدم أولًا بترتيب السلسلة نفسه، ثم النشط أخيرًا)
    for gist_id in chain:
        if gist_id in seen_gist_ids:
            continue
        seen_gist_ids.add(gist_id)
        try:
            files = main_files if gist_id == GIST_ID else _fetch_gist_files(gist_id)
        except SimulatorDataError:
            raise
        except Exception as e:
            # لا نتيجة فوق أرشيف ناقص: الأحوط إيقاف المحاكاة كلها بدل
            # إرسال رقم ناقص بتحذير قد لا يُقرأ.
            raise SimulatorDataError(
                f"تعذّر جلب Gist الأرشيف {gist_id} ضمن السلسلة: {_safe_error(e)}") from e
        trades, n_files = _archive_trades_from_files(files)
        all_trades.extend(trades)
        archives_found += n_files

    # احتياطًا: لو فيه ملفات أرشيف بالـGist الرئيسي نفسه ولم يكن مذكورًا بالسلسلة (مثلاً
    # حالة قديمة قبل إضافة السلسلة، أو سلسلة فارغة) — لا نفقدها
    if GIST_ID not in seen_gist_ids:
        trades, n_files = _archive_trades_from_files(main_files)
        all_trades.extend(trades)
        archives_found += n_files

    # ثم السجل النشط (الأحدث)
    if ACTIVE_GIST_FILE in main_files:
        all_trades.extend(_read_trade_list(main_files[ACTIVE_GIST_FILE], ACTIVE_GIST_FILE))

    # تداخل النشط مع الأرشيف عند التدوير لا يحتسب الصفقة مرتين ولا يحجز
    # شريحتين: إزالة تكرار بـ trade_id الثابت أو بصمة المحتوى الكاملة.
    return dedupe_trades(all_trades), archives_found, False


def _trade_fingerprint(t):
    try:
        raw = json.dumps(t, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        raw = repr(sorted(t.items()))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def dedupe_trades(trades):
    """إزالة التكرار بـ trade_id الثابت إن وُجد، وإلا ببصمة المحتوى الكاملة."""
    seen, out = set(), []
    for t in trades:
        if not isinstance(t, dict):
            continue
        trade_id = t.get("trade_id")
        key = ("id", trade_id) if isinstance(trade_id, str) and trade_id \
            else ("fp", _trade_fingerprint(t))
        if key in seen:
            continue
        seen.add(key)
        out.append(t)
    return out


def parse_dt(s):
    """يحلّل طابع البوت «YYYY-MM-DD HH:MM:SS» (ساذج كما يكتبه scanner.py)،
    ويقبل صيغ ISO القريبة (T فاصلًا، كسور ثانية، منطقة زمنية تُحوَّل إلى
    UTC ساذج) كي لا تُستبعد صفقة سليمة لاختلاف شكلي. غير ذلك ValueError."""
    if not isinstance(s, str) or not s.strip():
        raise ValueError(f"طابع زمني غير صالح: {s!r}")
    text = s.strip()
    try:
        return dt.datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        pass
    iso = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    parsed = dt.datetime.fromisoformat(iso)  # يرفع ValueError عند الفساد
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return parsed


def _print_data_range_diagnostics(trades):
    """يطبع أقدم/أحدث تاريخ دخول وإغلاق موجود بكامل السجل (بدون أي فلترة نوع/فترة)،
    عشان تكتشف فورًا لو صار انقطاع بتحديث البيانات (السكانر توقف / تعطّل) بدل ما تفسّرها
    غلط كمشكلة بمنطق المحاكي."""
    opened_dates, closed_dates = [], []
    for t in trades:
        if t.get("opened_at"):
            try:
                opened_dates.append(parse_dt(t["opened_at"]))
            except Exception:
                pass
        if t.get("closed_at"):
            try:
                closed_dates.append(parse_dt(t["closed_at"]))
            except Exception:
                pass
    now = dt.datetime.now()
    print("[تشخيص] نطاق تواريخ السجل الكامل (قبل أي فلترة):")
    if opened_dates:
        oldest, newest = min(opened_dates), max(opened_dates)
        print(f"  opened_at: من {oldest} إلى {newest} (أحدث دخول قبل {max((now - newest).days, 0)} يوم)")
    else:
        print("  opened_at: لا توجد تواريخ صالحة إطلاقًا")
    if closed_dates:
        oldest, newest = min(closed_dates), max(closed_dates)
        print(f"  closed_at: من {oldest} إلى {newest} (أحدث إغلاق قبل {max((now - newest).days, 0)} يوم)")
        if (now - newest).days >= 3:
            print(f"  ⚠️ تنبيه: أحدث صفقة مسجّلة عمرها {(now - newest).days} يوم — يرجّح توقف السكانر عن "
                  f"إضافة صفقات جديدة، وهذا سبب مختلف تمامًا عن أي خطأ بمنطق المحاكي نفسه.")
    else:
        print("  closed_at: لا توجد تواريخ صالحة إطلاقًا")


def trade_return_pct(t):
    # الحساب الموحّد (يدمج الإغلاق الجزئي إن وُجد) — انظر pnl.py
    return net_pnl_pct(t, 2 * FEE_PCT_PER_SIDE)


def _positive_finite(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        out = float(v)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) and out > 0 else None


def trade_return_pct_target(t, tp_index=0):
    """عائد الصفقة بافتراض الخروج عند الهدف المختار إن تحقق فعليًا (hit_tps)،
    وإلا عائدها الفعلي عند الإغلاق عبر pnl.py (جزئي مرجّح + عمولة).
    قيم هدف/دخول فاسدة لا تُختلق: تُعامل كأن الهدف لم يتحقق فيُستخدم الفعلي،
    وإن تعذّر الفعلي أيضًا رجع None فتُعدّ الصفقة غير قابلة للحساب.
    ملاحظة محافظة: الشريحة تبقى محجوزة حتى closed_at المسجّل حتى لو تحقق
    الهدف أبكر، فلا يُفترض تحرّر رأس المال قبل وقته الموثّق."""
    if not isinstance(t, dict):
        return None
    entry = _positive_finite(t.get("entry"))
    tps = t.get("tps") if isinstance(t.get("tps"), list) else []
    hit_tps = t.get("hit_tps") if isinstance(t.get("hit_tps"), list) else []
    hit = any(isinstance(h, int) and not isinstance(h, bool) and h == tp_index
              for h in hit_tps)
    if entry is not None and hit and len(tps) > tp_index:
        target = _positive_finite(tps[tp_index])
        if target is not None:
            return (target - entry) / entry * 100 - (2 * FEE_PCT_PER_SIDE)
    return trade_return_pct(t)


def simulate(trades, days, capital, max_concurrent, trade_type="all", archive_fetch_error=False, tp_target="tp1",
             debug=False, window_by="closed", since=None, since_mode="open", now=None):
    """محاكاة الشرائح المتزامنة. مدخلات غير صالحة (أيام/رأس مال/تزامن) ترفع
    ValueError بدل قسمة على صفر أو نتيجة سالبة الشرائح. now قابل للحقن
    للاختبار؛ الافتراضي لحظة التشغيل، وما بعدها مستقبل لا يدخل النتيجة."""
    if isinstance(days, bool) or not isinstance(days, (int, float)) \
            or not math.isfinite(days) or days <= 0:
        raise ValueError("days يجب أن يكون عددًا موجبًا")
    if isinstance(capital, bool) or not isinstance(capital, (int, float)) \
            or not math.isfinite(capital) or capital <= 0:
        raise ValueError("capital يجب أن يكون مبلغًا موجبًا منتهيًا")
    if isinstance(max_concurrent, bool) or not isinstance(max_concurrent, int) \
            or max_concurrent < 1:
        raise ValueError("max_concurrent يجب أن يكون عددًا صحيحًا >= 1")
    if tp_target not in TP_TARGET_INDEX:
        raise ValueError(f"tp_target غير معروف: {tp_target!r}")
    if window_by not in ("closed", "opened") or since_mode not in ("open", "capped"):
        raise ValueError("window_by/since_mode غير صالح")
    tp_index = TP_TARGET_INDEX[tp_target]
    now = now if now is not None else dt.datetime.now()

    end_cap = None
    if since is not None:
        cutoff = since
        if since_mode == "capped":
            end_cap = since + dt.timedelta(days=days)
        # since_mode == "open" -> بدون سقف، لحد الآن
    else:
        cutoff = now - dt.timedelta(days=days)

    slot_amount = capital / max_concurrent

    if debug:
        _print_data_range_diagnostics(trades)
        if since is not None:
            print(f"[تشخيص] نقطة بداية ثابتة (--since): {cutoff}  |  وضع: {since_mode}"
                  + (f"  |  سقف النافذة: {end_cap}" if end_cap else "  |  بدون سقف (حتى الآن)"))
        else:
            print(f"[تشخيص] معيار نافذة الفترة المستخدم: {window_by} "
                  f"({'تاريخ الإغلاق' if window_by == 'closed' else 'تاريخ الدخول'}) | cutoff: {cutoff}")

    # عدادات تشخيص: كم صفقة استُبعدت بكل مرحلة، عشان نعرف بالضبط وين تضيع صفقات النوع المطلوب
    total_seen = 0
    excluded_no_dates = 0
    excluded_wrong_type = 0
    excluded_bad_date_format = 0
    excluded_before_cutoff = 0
    excluded_after_cap = 0
    excluded_invalid = 0      # ليست قاموسًا، أو إغلاق قبل فتح
    excluded_future = 0       # فتح/إغلاق بعد لحظة التشغيل: لا نظر للمستقبل
    type_seen_total = 0  # صفقات من نفس trade_type بغض النظر عن أي فلتر ثاني

    window = []
    for t in trades:
        total_seen += 1
        if not isinstance(t, dict):
            excluded_invalid += 1
            continue
        is_target_type = (trade_type == "all" or t.get("type", "official") == trade_type)
        if is_target_type:
            type_seen_total += 1

        if not t.get("opened_at") or not t.get("closed_at"):
            if is_target_type:
                excluded_no_dates += 1
            continue
        if trade_type != "all" and t.get("type", "official") != trade_type:
            excluded_wrong_type += 1
            continue
        try:
            opened_at = parse_dt(t["opened_at"])
            closed_at = parse_dt(t["closed_at"])
        except Exception:
            if is_target_type:
                excluded_bad_date_format += 1
            continue

        if closed_at < opened_at:
            if is_target_type:
                excluded_invalid += 1
            continue
        if opened_at > now or closed_at > now:
            if is_target_type:
                excluded_future += 1
            continue

        window_ref = closed_at if window_by == "closed" else opened_at
        if window_ref < cutoff:
            if is_target_type:
                excluded_before_cutoff += 1
            continue
        if end_cap is not None and window_ref > end_cap:
            if is_target_type:
                excluded_after_cap += 1
            continue

        window.append({**t, "_opened_at": opened_at, "_closed_at": closed_at})

    if debug:
        print(f"[تشخيص] إجمالي الصفقات بالسجل: {total_seen}")
        print(f"[تشخيص] صفقات من النوع المطلوب ({trade_type}) قبل أي استبعاد: {type_seen_total}")
        print(f"[تشخيص] من نفس النوع، استُبعدت لعدم اكتمال opened_at/closed_at: {excluded_no_dates}")
        print(f"[تشخيص] من نفس النوع، استُبعدت بسبب صيغة تاريخ غير صالحة: {excluded_bad_date_format}")
        print(f"[تشخيص] من نفس النوع، استُبعدت لأنها أقدم من نقطة البداية (cutoff): {excluded_before_cutoff}")
        if end_cap is not None:
            print(f"[تشخيص] من نفس النوع، استُبعدت لأنها بعد سقف النافذة (end_cap): {excluded_after_cap}")
        print(f"[تشخيص] من نفس النوع، استُبعدت لبيانات غير صالحة (إغلاق قبل فتح/ليست سجلًا): {excluded_invalid}")
        print(f"[تشخيص] من نفس النوع، استُبعدت لأن توقيتها بعد لحظة التشغيل (مستقبل): {excluded_future}")
        print(f"[تشخيص] صفقات دخلت نافذة الفترة (window) قبل فلترة التزامن: {len(window)}")

    # ترتيب حتمي عند تساوي وقت الفتح: بالإغلاق ثم trade_id/الرمز، فلا تعتمد
    # نتيجة حجز الشرائح على ترتيب وصول السجلات من الأرشيف.
    window.sort(key=lambda t: (t["_opened_at"], t["_closed_at"],
                               str(t.get("trade_id") or t.get("symbol") or "")))

    incomplete_warning = archive_fetch_error

    open_slots = []
    taken, skipped = [], 0

    for t in window:
        open_slots = [c for c in open_slots if c > t["_opened_at"]]
        if len(open_slots) < max_concurrent:
            open_slots.append(t["_closed_at"])
            taken.append(t)
        else:
            skipped += 1

    if debug:
        print(f"[تشخيص] صفقات فعليًا أُخذت (بعد حدود التزامن/رأس المال): {len(taken)}")
        print(f"[تشخيص] صفقات تُجوهلت لعدم توفر شريحة فارغة: {skipped}")

    by_type = {}
    by_reason = {}
    total_profit = 0.0
    wins = losses = neutral = uncomputable = 0

    for t in taken:
        reason = t.get("closed_reason") or "UNKNOWN"
        by_reason[reason] = by_reason.get(reason, 0) + 1
        pct = trade_return_pct_target(t, tp_index)
        if pct is None or not math.isfinite(pct):
            # حجزت شريحة فعلًا لكن عائدها لا يمكن حسابه بثقة: تُعدّ وتُعلن،
            # ولا تختفي من العدد كما كانت (n كان wins+losses فقط).
            uncomputable += 1
            continue
        profit = slot_amount * pct / 100
        total_profit += profit
        if pct > 0:
            wins += 1
        elif pct < 0:
            losses += 1
        else:
            neutral += 1

        ttype = t.get("type", "official")
        b = by_type.setdefault(ttype, {"count": 0, "profit": 0.0, "wins": 0, "losses": 0})
        b["count"] += 1
        b["profit"] += profit
        if pct > 0:
            b["wins"] += 1
        elif pct < 0:
            b["losses"] += 1

    n = wins + losses + neutral
    decisive = wins + losses
    win_rate = round(wins / decisive * 100, 1) if decisive else 0.0
    total_profit = round(total_profit, 2)

    return {
        "n": n,
        "taken": len(taken),
        "uncomputable": uncomputable,
        "neutral": neutral,
        "excluded_future": excluded_future,
        "excluded_invalid": excluded_invalid,
        "by_reason": by_reason,
        "fee_pct_per_side": FEE_PCT_PER_SIDE,
        "skipped": skipped,
        "wins": wins,
        "losses": losses,
        "win_rate": win_rate,
        "capital": capital,
        "slot_amount": round(slot_amount, 2),
        "max_concurrent": max_concurrent,
        "trade_type": trade_type,
        "tp_target": tp_target,
        "total_profit": total_profit,
        # الرصيد من الربح المقرّب نفسه المعروض، فلا يختلف المجموع الظاهر بسنت
        "final_balance": round(capital + total_profit, 2),
        "by_type": by_type,
        "incomplete_warning": incomplete_warning,
        "since": since,
        "since_mode": since_mode,
        "end_cap": end_cap,
        "days": days,
    }


def format_message(days, res, archives_found=0):
    type_label = "الكل" if res["trade_type"] == "all" else TYPE_LABELS.get(res["trade_type"], res["trade_type"])
    tp_label = res.get("tp_target", "tp1").upper()

    if res.get("since") is not None:
        since = res["since"]
        if res.get("end_cap") is not None:
            period_label = f"من {since:%Y-%m-%d %H:%M} إلى {res['end_cap']:%Y-%m-%d %H:%M} (سقف {days} يوم بعد الـ Reset)"
        else:
            period_label = f"منذ الـ Reset ({since:%Y-%m-%d %H:%M}) وحتى الآن"
    else:
        period_label = f"آخر {days} يوم"

    lines = [
        f"💰 محاكاة أرباح {period_label} — نوع الصفقات: {type_label} — هدف الخروج: {tp_label} — رأس مال {res['capital']:.0f}$ "
        f"({res['max_concurrent']} صفقات متزامنة كحد أقصى، {res['slot_amount']:.0f}$ لكل شريحة)"
    ]
    if archives_found:
        lines.append(f"📦 تم دمج {archives_found} ملف أرشيف مع السجل النشط لتغطية الفترة كاملة")

    if res["incomplete_warning"]:
        lines.append("⚠️ تنبيه: صار خطأ فعلي أثناء جلب أحد Gists الأرشيف (راجع سجل التشغيل/logs) — قد لا تكون البيانات كاملة.")

    if res["n"] == 0:
        if res.get("taken"):
            lines.append(f"أُخذت {res['taken']} صفقة بحدود رأس المال والتزامن لكن عائدها "
                         f"غير قابل للحساب بثقة (بيانات دخول/خروج ناقصة) — لا نتيجة مالية.")
        else:
            lines.append("لا توجد صفقات دخلت خلال هذه الفترة (بحدود رأس المال والتزامن المحدد).")
        return "\n".join(lines)

    sign = "🟢" if res["total_profit"] >= 0 else "🔴"
    neutral_txt = f" / محايدة {res['neutral']}" if res.get("neutral") else ""
    lines.append(f"عدد الصفقات المنفذة: {res['n']} (رابحة {res['wins']} / خاسرة {res['losses']}{neutral_txt} — نجاح {res['win_rate']}% من الحاسمة)")
    if res.get("uncomputable"):
        lines.append(f"⚠️ {res['uncomputable']} صفقة مأخوذة عائدها غير قابل للحساب بثقة واستُبعدت من النتيجة المالية")
    if res.get("excluded_future"):
        lines.append(f"⚠️ استُبعدت {res['excluded_future']} صفقة بتوقيت بعد لحظة التشغيل (لا نظر للمستقبل)")
    if res["skipped"]:
        lines.append(f"⏭️ إشارات تم تجاهلها لعدم توفر شريحة فارغة: {res['skipped']}")
    lines.append(f"{sign} صافي الربح/الخسارة: {res['total_profit']:+.2f}$")
    lines.append(f"الرصيد: {res['capital']:.0f}$ ← {res['final_balance']:.2f}$")

    if res["by_type"]:
        lines.append("— حسب النوع —")
        for ttype, b in res["by_type"].items():
            label = TYPE_LABELS.get(ttype, ttype)
            lines.append(f"{label}: {b['count']} صفقة | {b['profit']:+.2f}$ | نجاح {round(b['wins']/(b['wins']+b['losses'])*100,1) if (b['wins']+b['losses']) else 0}%")

    if res.get("by_reason"):
        lines.append("— حسب سبب الإغلاق (الصفقات المأخوذة) —")
        for reason, count in sorted(res["by_reason"].items(),
                                     key=lambda kv: (-kv[1], str(kv[0]))):
            lines.append(f"{REASON_LABELS.get(reason, f'غير معروف ({reason})')}: {count}")

    note = (
        "(محاكاة واقعية: رأس المال مقسوم على شرائح متزامنة، والإشارات الزائدة عند امتلاء الشرائح تُتجاهل، "
        f"بعد خصم رسوم تداول تقديرية {res.get('fee_pct_per_side', FEE_PCT_PER_SIDE):g}% لكل جهة — أي صفقة وصلت فعليًا لهدف {tp_label} في أي وقت تُحسب "
        "بربح ذلك الهدف مباشرة (بغض النظر عمّا حصل بعده)، وما لم تصله يُحتسب عائدها الفعلي المسجّل عند الإغلاق)"
    )
    lines.append(note)
    return "\n".join(lines)


def send_telegram(text):
    """يرسل النتيجة عبر تيليجرام. يرجع True عند النجاح، وFalse عند غياب
    الإعداد أو فشل الإرسال (يقرر main رمز الخروج). الأخطاء منقّاة من
    الأسرار: رابط الطلب نفسه يحمل سر البوت فلا يُطبع خامًا أبدًا."""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("⚠️ TELEGRAM_BOT_TOKEN أو TELEGRAM_CHAT_ID غير موجودين — سيتم الاكتفاء بالطباعة.")
        return False
    try:
        data = urllib.parse.urlencode({"chat_id": TELEGRAM_CHAT_ID, "text": text}).encode("utf-8")
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        req = urllib.request.Request(url, data=data, method="POST")
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read()
        return True
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "ignore") if hasattr(e, "read") else ""
        print(f"فشل إرسال رسالة تيليجرام: HTTP {e.code} {_redact_secrets(body)[:200]}",
              file=sys.stderr)
        return False
    except Exception as e:
        print(f"خطأ إرسال تيليجرام: {_safe_error(e)}", file=sys.stderr)
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=10,
                         help="بدون --since: عدد الأيام للرجوع للخلف من الآن. مع --since وWith --since-mode capped: "
                              "طول النافذة (أيام) بعد نقطة الـ Reset.")
    parser.add_argument("--amount", type=float, default=400, help="رأس المال الإجمالي (وليس لكل صفقة)")
    parser.add_argument("--type", type=str, default="all",
                         choices=["all", "official", "early", "breakout", "experimental"])
    parser.add_argument("--tp", type=str, default="tp1", choices=["tp1", "tp2", "tp3"],
                         help="الهدف الذي يُحتسب الخروج عنده إذا تحقق فعليًا (افتراضي: tp1)")
    parser.add_argument("--window-by", type=str, default="closed", choices=["closed", "opened"],
                         help="معيار نافذة الفترة --days: closed = حسب تاريخ الإغلاق (الافتراضي والأصحّ "
                              "لسؤال 'شو صار بمحفظتي بآخر N يوم')، opened = حسب تاريخ الدخول (السلوك القديم)")
    parser.add_argument("--since", type=str, default=None,
                         help="نقطة بداية ثابتة بصيغة 'YYYY-MM-DD HH:MM:SS' (مثلاً لحظة عمل Reset كامل للبوت)، "
                              "تحل محل حساب cutoff من --days. راجع --since-mode لتحديد هل فيه سقف زمني أو لا.")
    parser.add_argument("--since-mode", type=str, default="open", choices=["open", "capped"],
                         help="فقط مع --since. open (افتراضي) = من لحظة الـ Reset لحد الآن بدون سقف. "
                              "capped = نافذة ثابتة أقصاها --days يوم بعد لحظة الـ Reset، حتى لو تجاوزها الوقت الحالي.")
    parser.add_argument("--debug", action="store_true", help="طباعة تفاصيل تشخيصية عن سبب استبعاد الصفقات")
    args = parser.parse_args()

    if args.days <= 0:
        parser.error("--days يجب أن يكون عددًا صحيحًا موجبًا")
    if not math.isfinite(args.amount) or args.amount <= 0:
        parser.error("--amount يجب أن يكون مبلغًا موجبًا منتهيًا")
    try:
        since_dt = parse_dt(args.since) if args.since else None
    except ValueError:
        parser.error("--since يجب أن يكون بصيغة 'YYYY-MM-DD HH:MM:SS'")
    if bool(TELEGRAM_BOT_TOKEN) != bool(TELEGRAM_CHAT_ID):
        print("❌ إعداد تيليجرام ناقص: TELEGRAM_BOT_TOKEN وTELEGRAM_CHAT_ID معًا أو لا شيء",
              file=sys.stderr)
        return 2
    if not GIST_TOKEN or not GIST_ID:
        print("❌ متغيرات بيئة مطلوبة مفقودة: GIST_TOKEN و/أو GIST_ID", file=sys.stderr)
        return 2

    try:
        trades, archives_found, archive_fetch_error = fetch_all_trades()
        res = simulate(trades, args.days, args.amount, MAX_CONCURRENT, args.type, archive_fetch_error, args.tp,
                        debug=args.debug, window_by=args.window_by, since=since_dt, since_mode=args.since_mode)
    except Exception as e:
        # لا نتيجة ولا إرسال فوق بيانات ناقصة/تالفة، والتشغيل يظهر فاشلًا
        print(f"❌ فشلت المحاكاة — لم تُرسل أي نتيجة: {_safe_error(e)}", file=sys.stderr)
        return 1
    message = format_message(args.days, res, archives_found)

    print(message)
    if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
        return 0 if send_telegram(message) else 1
    send_telegram(message)  # يطبع تحذير الاكتفاء بالطباعة كما كان محليًا
    return 0


if __name__ == "__main__":
    sys.exit(main())
