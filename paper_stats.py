#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
paper_stats.py — تقرير أداء المحفظة الوهمية (Paper Trading)
=============================================================
نظير trade_stats.py لكن للمحفظة الوهمية: يجيب "أي نوع إشارة هو الأفضل فعليًا؟"
(official / early / breakout / experimental) ثم يفصّل داخل كل نوع أي العوامل/الظروف تنجح.

يحسب الآن 5 محافظ وهمية:
  1) الرئيسية: تتداول كل الإشارات معًا (الصفقات بدون حقل "portfolio")
  2-5) أربع محافظ فرعية مستقلة، واحدة لكل نوع إشارة (الحقل "portfolio" = sub_official / sub_early /
       sub_breakout / sub_experimental)، لكلٍّ رأس مال مستقل (400$ افتراضيًا)
ويعرض مقارنة بين الخمس ثم تفصيلًا لكل محفظة. الحالة الحالية للفرعية من paper_sub_portfolios.json.

التحميل: السجل النشط (paper_closed_trades.json) + كل ملفات الأرشيف (paper_closed_trades_archive_NNNN.json)
عبر paper_archive_gists_chain.json و paper_archive_index.json — سواء داخل الـGist الرئيسي أو Gists الأرشيف المنفصلة.
للقراءة فقط: لا يعدّل شيئًا في الـGist.

المتغيرات (Secrets):
    GIST_TOKEN (أو PAPER_GIST_TOKEN)   توكن GitHub
    PAPER_GIST_ID                      افتراضي: نفس المعرّف الموجود في paper_trading.py
    PAPER_TELEGRAM_TOKEN, PAPER_TELEGRAM_CHAT_ID   اختياري لإرسال التقرير
اختياري:
    PAPER_TRADING_FEE_PCT   (0.2)  يُستخدم فقط لو الصفقة بلا pnl_pct مخزّن
    BREAKEVEN_BAND_PCT      (0.1)
    MIN_TRADES_FOR_VERDICT  (30)
    ALLOW_PARTIAL           لو 1: يكمل حتى لو فشل جلب Gist أرشيف

الاستخدام:
    python paper_stats.py
    python paper_stats.py --since "2026-09-17 22:00:00"     # فقط الصفقات المغلقة بعد لحظة الـ Reset
    python paper_stats.py --portfolio early                 # محفظة واحدة فقط: main/official/early/breakout/experimental
"""

import os
import re
import sys
import json
import math
import argparse
import statistics
import datetime as dt

import requests

# ---------------------------------------------------------------- تنقية الأسرار
_SECRET_ENV_RE = re.compile(
    r"(TOKEN|SECRET|PASSWORD|PASSWD|API[_-]?KEY|AUTHORIZATION|PRIVATE[_-]?KEY)", re.I)


def _redact_secrets(value):
    """يحجب أي سرّ معروف القيمة أو بصيغة معروفة من أي نص قبل طباعته/إرساله."""
    text = str(value)
    values = {os.environ.get(n) for n in ("PAPER_TELEGRAM_TOKEN", "PAPER_GIST_TOKEN", "GIST_TOKEN")}
    values |= {v for n, v in os.environ.items()
               if v and len(v) >= 8 and _SECRET_ENV_RE.search(n)}
    for secret in sorted((v for v in values if v and len(str(v)) >= 8),
                         key=lambda v: len(str(v)), reverse=True):
        text = text.replace(str(secret), "[محجوب]")
    text = re.sub(r"(api\.telegram\.org/bot)[^/\s'\"]+", r"\1[محجوب]", text)
    text = re.sub(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b", "[محجوب]", text)
    text = re.sub(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b",
                  "[محجوب]", text)
    text = re.sub(r"(?i)\b(authorization\s*[:=]\s*(?:token|bearer)?\s*)[^\s,;'\"]+",
                  r"\1[محجوب]", text)
    text = re.sub(r"(?i)\b((?:access_token|auth_token|api_key|apikey|token|secret|password)=)"
                  r"[^&\s'\"]+", r"\1[محجوب]", text)
    return text


def _safe_error(exc):
    return f"{type(exc).__name__}: {_redact_secrets(exc)}"


def _env_float(name, default, minimum, maximum):
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return float(default)
    try:
        val = float(raw)
    except (TypeError, ValueError):
        val = None
    if val is None or not math.isfinite(val) or not (minimum <= val <= maximum):
        print(f"⚠️ إعداد بيئة غير صالح {name} — استُخدم الافتراضي {default}")
        return float(default)
    return val


def _env_int(name, default, minimum, maximum):
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return int(default)
    try:
        val = int(str(raw).strip(), 10)
    except (TypeError, ValueError):
        val = None
    if val is None or not (minimum <= val <= maximum):
        print(f"⚠️ إعداد بيئة غير صالح {name} — استُخدم الافتراضي {default}")
        return int(default)
    return val


# ---------------------------------------------------------------- الإعدادات
GIST_TOKEN = os.environ.get("PAPER_GIST_TOKEN") or os.environ.get("GIST_TOKEN")
# لا معرّف افتراضي مكتوب بالكود (كما في paper_trading.py المصحح): غياب السرّ
# يعني التوقف الصريح، لا قراءة Gist قديم/خاطئ وتقديمه كأنه الحالي.
GIST_ID = os.environ.get("PAPER_GIST_ID", "")
TELEGRAM_TOKEN = os.environ.get("PAPER_TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("PAPER_TELEGRAM_CHAT_ID")

CLOSED_FILE = "paper_closed_trades.json"
ARCHIVE_PREFIX = "paper_closed_trades_archive_"
ARCHIVE_CHAIN_FILE = "paper_archive_gists_chain.json"
ARCHIVE_INDEX_FILE = "paper_archive_index.json"
BALANCE_FILE = "paper_balance.json"
POSITIONS_FILE = "paper_positions.json"
SUB_STATE_FILE = "paper_sub_portfolios.json"   # {type: {"balance": {...}, "positions": [...]}}

FEE_PCT = _env_float("PAPER_TRADING_FEE_PCT", 0.2, 0.0, 100.0)
BE_BAND = _env_float("BREAKEVEN_BAND_PCT", 0.1, 0.0, 100.0)
MIN_N = _env_int("MIN_TRADES_FOR_VERDICT", 30, 1, 100000)
ALLOW_PARTIAL = os.environ.get("ALLOW_PARTIAL", "0").strip() == "1"
DEFAULT_SIZE = 50.0  # حجم الشريحة الافتراضي لو الصفقة بلا size_usd

TYPES = [
    ("official", "🔴 رسمية"),
    ("early", "🔵 مبكرة"),
    ("breakout", "🟠 انفجار"),
    ("experimental", "🟣 تجريبية"),
]
TYPE_KEYS = [k for k, _ in TYPES]
TYPE_LABEL = dict(TYPES)
DEFAULT_CAPITAL = 400.0
# المحافظ الخمس: الرئيسية + فرعية لكل نوع. مفتاح الصفقة = حقل "portfolio" (غيابه = main)
PORTFOLIOS = [("main", "💼 الرئيسية (كل الإشارات)")] + [(f"sub_{k}", f"محفظة {lbl}") for k, lbl in TYPES]
PORTFOLIO_KEYS = [k for k, _ in PORTFOLIOS]
TYPE_SHORT = {"official": "رسمية", "early": "مبكرة", "breakout": "انفجار", "experimental": "تجريبية"}

CLOSED_REASON_AR = {
    "TP": "تحقق الهدف", "TP1": "تحقق الهدف TP1", "TP2": "تحقق الهدف الممتد TP2 (العداء)",
    "SL": "ضرب وقف الخسارة", "SL_TRAIL": "خروج العداء (وقف متحرك)",
    "BE_EXIT": "إغلاق عند التعادل", "PROFIT_LOCK_EXIT": "إغلاق عند وقف قفل الربح",
    "EXPIRED": "انتهت صلاحية المراقبة (سقف زمني)",
    "REGIME_EXIT": "خروج احترازي — انقلاب السوق (حماية)",
    "REVERSAL_EXIT": "خروج مبكر — انعكاس عملة الصفقة (حارس الانعكاس)",
}


def closed_reason_ar(reason):
    if not isinstance(reason, str) or not reason:
        return "غير مسجّل"
    ar = CLOSED_REASON_AR.get(reason)
    return f"{ar} ({reason})" if ar else reason

FLAG_KEYS = [
    ("squeeze", "انضغاط تقلب (Squeeze)"),
    ("accumulation", "تراكم صامت (Accumulation)"),
    ("divergence", "دايفرجنس (Divergence)"),
    ("momentum", "زخم (Momentum)"),
    ("extended", "امتداد زائد (Overextension)"),
    ("vol_confirm", "تأكيد الحجم"),
    ("obv_confirm", "تأكيد OBV"),
    ("htf_aligned", "توافق فريم أعلى"),
    ("di_confirm", "تأكيد +DI/-DI"),
    ("momentum_agree", "اتفاق EMA/MACD"),
    ("macd_bull", "MACD إيجابي"),
    ("trend_up", "اتجاه EMA صاعد"),
    ("ranging", "سوق عرضي (ADX منخفض)"),
    ("near_resistance", "قرب مقاومة"),
]
BREAKOUT_FACTORS = {"trend_support": "دعم اتجاه EMA7/14", "macd_bull": "MACD إيجابي", "rsi_ok": "RSI صحي"}
EXPERIMENTAL_FACTORS = {"trend_support": "دعم اتجاه EMA7/14", "volume_confirm": "تأكيد حجم + OBV",
                        "mfi_bullish": "تدفق أموال صاعد (MFI)"}
RSI_LABELS = {1: "تشبع بيعي (RSI<35)", 0: "محايد", -1: "تشبع شرائي (RSI>65)"}
BB_LABELS = {1: "عند الحد السفلي", 0: "منتصف النطاق", -1: "عند الحد العلوي"}

SEP = "═" * 31


# ---------------------------------------------------------------- تحميل البيانات
def _headers():
    return {"Authorization": f"token {GIST_TOKEN}", "Accept": "application/vnd.github+json"}


class DataError(RuntimeError):
    """بيانات مصدر تالفة/ناقصة: التقرير يتوقف بدل أرقام صامتة خاطئة."""


def _short_id(gist_id):
    gid = str(gist_id or "")
    return f"{gid[:8]}…" if len(gid) > 8 else gid


def _fetch_gist_files(gist_id):
    try:
        r = requests.get(f"https://api.github.com/gists/{gist_id}",
                         headers=_headers(), timeout=30)
        r.raise_for_status()
        files = r.json().get("files", {})
    except Exception as e:
        raise DataError(f"تعذّر جلب Gist {_short_id(gist_id)}: {_safe_error(e)}") from e
    if not isinstance(files, dict):
        raise DataError(f"رد Gist {_short_id(gist_id)} بلا قاموس ملفات صالح")
    return files


def _read_file_text(entry, filename):
    """المحتوى الكامل: المقتطع/الناقص عن الحجم المعلن يُجلب من raw_url، وأي تعذّر
    يرفع DataError — لا جزئي ولا فارغ يُعامل كأنه «لا صفقات/لا رصيد»."""
    if not isinstance(entry, dict):
        raise DataError(f"{filename}: بيانات الملف غير صالحة")
    content, size = entry.get("content"), entry.get("size")
    size = size if isinstance(size, (int, float)) and not isinstance(size, bool) and size >= 0 else 0
    if not entry.get("truncated") and isinstance(content, str):
        if size == 0 or len(content.encode("utf-8")) >= size:
            return content
    if not entry.get("truncated") and content is None and size == 0:
        return ""
    raw_url = entry.get("raw_url")
    if not isinstance(raw_url, str) or not raw_url.startswith("https://"):
        raise DataError(f"{filename}: المحتوى مقتطع/غير صالح ولا يوجد raw_url آمن")
    try:
        rr = requests.get(raw_url, headers=_headers(), timeout=30)
        rr.raise_for_status()
        rr.encoding = "utf-8"
        text = rr.text
    except Exception as e:
        raise DataError(f"{filename}: فشلت القراءة الكاملة من raw_url: {_safe_error(e)}") from e
    if size and len(text.encode("utf-8")) < size:
        raise DataError(f"{filename}: المحتوى المجلوب أقصر من الحجم المعلن")
    return text


def _read_json_file(entry, filename):
    text = _read_file_text(entry, filename)
    if not text.strip():
        raise DataError(f"{filename}: الملف موجود لكنه فارغ — لن يُعامل كأنه غير موجود")
    try:
        return json.loads(text)
    except Exception as e:
        raise DataError(f"{filename}: محتوى JSON تالف: {_safe_error(e)}") from e


def _read_trade_list(entry, filename):
    data = _read_json_file(entry, filename)
    if not isinstance(data, list) or any(not isinstance(t, dict) for t in data):
        raise DataError(f"{filename}: المحتوى ليس قائمة صفقات صالحة")
    return data


def _read_json_dict(entry, filename):
    data = _read_json_file(entry, filename)
    if not isinstance(data, dict):
        raise DataError(f"{filename}: المحتوى ليس قاموسًا")
    return data


def _archive_names(files):
    return sorted(fn for fn in files if fn.startswith(ARCHIVE_PREFIX))


def _archive_gist_ids(main_files):
    """(المعرفات، المشاكل): سلسلة/فهرس تالف مشكلة صريحة لا تُبتلع فيختفي أرشيف."""
    ids, problems = [], []
    if ARCHIVE_CHAIN_FILE in main_files:
        try:
            chain = _read_json_file(main_files[ARCHIVE_CHAIN_FILE], ARCHIVE_CHAIN_FILE)
            if not isinstance(chain, list) or any(
                    not isinstance(x, str) or not x for x in chain):
                raise DataError(f"{ARCHIVE_CHAIN_FILE}: ليس قائمة معرفات صالحة")
            ids.extend(chain)
        except Exception as e:
            problems.append(str(e) if isinstance(e, DataError) else _safe_error(e))
    if ARCHIVE_INDEX_FILE in main_files:
        try:
            index = _read_json_dict(main_files[ARCHIVE_INDEX_FILE], ARCHIVE_INDEX_FILE)
            ids.extend(str(k) for k in index.keys() if k)
        except Exception as e:
            problems.append(str(e) if isinstance(e, DataError) else _safe_error(e))
    seen, out = set(), []
    for g in ids:
        if g not in seen:
            seen.add(g)
            out.append(g)
    return out, problems


def _dedupe(trades):
    """لا احتساب مزدوج نشط/أرشيف: الهوية trade_id الثابت، وإلا بصمة المحتوى.
    عند تكرار المعرف تُبقى النسخة الأغنى بالحقول، وعند التعادل الأخيرة."""
    pos, out = {}, []
    for t in trades:
        tid = t.get("trade_id")
        key = ("id", tid) if isinstance(tid, str) and tid else (
            "fp", json.dumps(t, sort_keys=True, ensure_ascii=False, default=str))
        if key in pos:
            idx = pos[key]
            if sum(v is not None and v != "" for v in t.values()) >= \
                    sum(v is not None and v != "" for v in out[idx].values()):
                out[idx] = t
            continue
        pos[key] = len(out)
        out.append(t)
    return out, len(trades) - len(out)


def load_all():
    """يرجع (الصفقات، ملاحظات، balance أو None، positions أو None، sub_state أو None)
    كلها من لقطة Gist الرئيسي نفسها. الغائب فعلًا = None (غير معروف) لا صفر/فراغ،
    والتالف مشكلة توقف التقرير إلا مع ALLOW_PARTIAL=1 مصرَّحًا بها."""
    if not GIST_TOKEN or not GIST_ID:
        raise DataError("PAPER_GIST_TOKEN/GIST_TOKEN أو PAPER_GIST_ID غير موجودين.")
    main_files = _fetch_gist_files(GIST_ID)
    if CLOSED_FILE not in main_files:
        raise DataError(f"لم يتم العثور على '{CLOSED_FILE}' داخل Gist المحفظة الوهمية. "
                        f"الملفات: {sorted(main_files)[:20]}")

    trades, problems, notes = [], [], []

    for name in _archive_names(main_files):
        try:
            part = _read_trade_list(main_files[name], name)
        except Exception as e:
            problems.append(str(e) if isinstance(e, DataError) else _safe_error(e))
            continue
        notes.append(f"[الرئيسي] {name}: {len(part)} صفقة")
        trades.extend(part)

    ids, chain_problems = _archive_gist_ids(main_files)
    problems.extend(chain_problems)
    notes.append(f"عدد Gists الأرشيف في السلسلة: {len(ids)}")
    for aid in ids:
        if aid == GIST_ID:
            continue
        try:
            files = _fetch_gist_files(aid)
            names = _archive_names(files)
            if not names:
                raise DataError(f"Gist أرشيف {_short_id(aid)} بلا أي ملف أرشيف")
            cnt = 0
            for name in names:
                part = _read_trade_list(files[name], name)
                cnt += len(part)
                trades.extend(part)
            notes.append(f"[أرشيف {_short_id(aid)}] {cnt} صفقة")
        except Exception as e:
            problems.append(str(e) if isinstance(e, DataError) else _safe_error(e))

    active = _read_trade_list(main_files[CLOSED_FILE], CLOSED_FILE)
    notes.append(f"{CLOSED_FILE} (النشط): {len(active)} صفقة")
    trades.extend(active)

    trades, removed = _dedupe(trades)
    if removed:
        notes.append(f"تم حذف {removed} سجل مكرر (بهوية trade_id أو تطابق تام)")

    balance = positions = sub_state = None
    for filename, reader, attr in ((BALANCE_FILE, _read_json_dict, "balance"),
                                   (POSITIONS_FILE, _read_trade_list, "positions"),
                                   (SUB_STATE_FILE, _read_json_dict, "sub_state")):
        if filename not in main_files:
            notes.append(f"{filename} غير موجود — قيمته غير معروفة")
            continue
        try:
            value = reader(main_files[filename], filename)
        except Exception as e:
            problems.append(str(e) if isinstance(e, DataError) else _safe_error(e))
            continue
        if attr == "balance":
            balance = value
        elif attr == "positions":
            positions = value
        else:
            sub_state = value

    if problems:
        msg = "⚠️ فشل جلب/قراءة جزء من البيانات:\n   - " + "\n   - ".join(problems)
        if ALLOW_PARTIAL:
            print(msg + "\n   (ALLOW_PARTIAL=1 → سيكمل بنتائج ناقصة مصرَّح بها)")
            notes.append("⚠️ النتائج ناقصة بسبب فشل قراءة بعض البيانات")
        else:
            raise DataError(msg + "\nتوقّف لتجنّب تقرير مضلّل. أعد المحاولة أو ضع ALLOW_PARTIAL=1.")
    return trades, notes, balance, positions, sub_state


# ---------------------------------------------------------------- الحسابات
def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        val = float(v)
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) else None


def _parse(s):
    try:
        return dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None


def _computed_pct(t):
    """صافي% من الدخول/الخروج مدمجًا الجزئي مرجّحًا وناقص العمولة مرة واحدة.
    جزئي منفّذ ببيانات فاسدة = None (مجهول) لا تجاهل ولا نسبة مفترضة."""
    e, x = _num(t.get("entry")), _num(t.get("exit_price"))
    if not e or not x or e <= 0 or x <= 0:
        return None
    gross = (x / e - 1) * 100
    if t.get("partial_done"):
        pe, ratio = _num(t.get("partial_exit_price")), _num(t.get("partial_ratio"))
        if not pe or pe <= 0 or ratio is None or not (0 < ratio < 1):
            return None
        gross = ratio * ((pe / e - 1) * 100) + (1 - ratio) * gross
    return gross - FEE_PCT


def prep(trades, since=None, stats=None):
    """يضيف _pct/_usd/_size(الأصلي)/_h/_opened/_closed/_pf. الاستبعادات تُعدّ في
    stats إن مُرّرت (نوع/محفظة/ربح مجهول/قبل since/حجم افتراضي) فلا انحياز صامت.
    pnl_pct المخزّن من paper_trading.py مدمج الجزئي أصلًا فهو المرجع، والحساب
    احتياط. size_usd بعد الجزئي هو الباقي فقط، فالأصلي = الباقي/(1-النسبة)."""
    if stats is not None:
        stats.update({"type": 0, "portfolio": 0, "no_pnl": 0, "since": 0,
                      "size_defaulted": 0, "backfilled": 0})
    out = []
    for t in trades:
        if not isinstance(t, dict) or t.get("type") not in TYPE_KEYS:
            if stats is not None:
                stats["type"] += 1
            continue
        pf = t.get("portfolio") or "main"
        if pf not in PORTFOLIO_KEYS:
            if stats is not None:
                stats["portfolio"] += 1
            continue
        pct = _num(t.get("pnl_pct"))
        if pct is None:
            pct = _computed_pct(t)
        if pct is None:
            if stats is not None:
                stats["no_pnl"] += 1
            continue
        opened, closed = _parse(t.get("opened_at")), _parse(t.get("closed_at"))
        if since and (closed is None or closed < since):
            if stats is not None:
                stats["since"] += 1
            continue
        size = _num(t.get("size_usd"))
        if size is None or size <= 0:
            size = DEFAULT_SIZE
            if stats is not None:
                stats["size_defaulted"] += 1
        elif t.get("partial_done"):
            ratio = _num(t.get("partial_ratio"))
            if ratio is not None and 0 < ratio < 1:
                size = size / (1 - ratio)
        usd = _num(t.get("pnl_usd"))
        if usd is None:
            usd = size * pct / 100
        hours = None
        if opened and closed and closed >= opened:
            hours = (closed - opened).total_seconds() / 3600
        if stats is not None and t.get("market_regime_backfilled") is True:
            stats["backfilled"] += 1
        out.append({**t, "_pct": pct, "_usd": usd, "_size": size, "_h": hours,
                    "_opened": opened, "_closed": closed, "_pf": pf})
    return out


def _t_crit_975(df):
    if df < 1:
        return 0.0
    table = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447,
             7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228, 12: 2.179, 15: 2.131,
             20: 2.086, 25: 2.060, 30: 2.042, 40: 2.021, 60: 2.000, 120: 1.980}
    if df in table:
        return table[df]
    return table[max(k for k in table if k < df)] if df < 120 else 1.96


def analyze(group):
    n = len(group)
    res = {"n": n}
    if n == 0:
        return res
    pcts = [t["_pct"] for t in group]
    wins = [p for p in pcts if p > BE_BAND]
    losses = [p for p in pcts if p < -BE_BAND]
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    mean = sum(pcts) / n
    sd = statistics.stdev(pcts) if n >= 2 else 0.0
    se = sd / math.sqrt(n) if n >= 2 else 0.0
    # PF على كل الموجب/السالب لا ما تجاوز نطاق التعادل فقط (انحياز عدّادات)
    gw = sum(p for p in pcts if p > 0)
    gl = abs(sum(p for p in pcts if p < 0))

    # عائد على رأس المال المحجوز: ربح $ ÷ (حجم × أيام احتفاظ) — يعاقب النوع الذي يحبس الشرائح طويلًا
    locked = sum(t["_size"] * t["_h"] / 24 for t in group if t["_h"] is not None)
    usd_timed = sum(t["_usd"] for t in group if t["_h"] is not None)
    hours = [t["_h"] for t in group if t["_h"] is not None]

    r_list = []
    for t in group:
        risk = _num(t.get("initial_risk"))
        e = _num(t.get("entry"))
        if not risk and e and _num(t.get("sl")):
            risk = e - _num(t.get("sl"))
        if risk and e and risk > 0:
            r_list.append(t["_pct"] / (risk / e * 100))

    # التراجع على المؤرّخة فقط: غير المؤرّخة في البداية كانت تشوّه المنحنى
    running = peak = dd = 0.0
    dated = [t for t in group if t.get("_closed") is not None]
    for t in sorted(dated, key=lambda x: x["_closed"]):
        running += t["_usd"]
        peak = max(peak, running)
        dd = max(dd, peak - running)

    reasons = {}
    for t in group:
        k = t.get("closed_reason", "?")
        reasons[k] = reasons.get(k, 0) + 1

    res.update({
        "wins": len(wins), "losses": len(losses), "flat": n - len(wins) - len(losses),
        "wr": len(wins) / n * 100,
        "be_wr": (abs(avg_loss) / (avg_win + abs(avg_loss)) * 100) if (wins and losses) else None,
        "avg_win": avg_win, "avg_loss": avg_loss,
        "mean": mean, "lo": mean - _t_crit_975(n - 1) * se, "hi": mean + _t_crit_975(n - 1) * se,
        "pf": (gw / gl) if gl > 0 else None,
        "total_usd": sum(t["_usd"] for t in group),
        "avg_h": (sum(hours) / len(hours)) if hours else None,
        "locked_ret": (usd_timed / locked * 100) if locked > 0 else None,
        "avg_r": (sum(r_list) / len(r_list)) if r_list else None, "dd_n": len(dated),
        "max_dd": dd, "reasons": reasons,
    })
    return res


def verdict_icon(r):
    if r["n"] < MIN_N:
        return "⚪"
    if r["lo"] > 0:
        return "🟢"
    if r["hi"] < 0:
        return "🔴"
    return "🟡"


def verdict_text(r):
    n = r["n"]
    if n < MIN_N:
        lean = "إيجابي" if r["mean"] > 0 else ("سلبي" if r["mean"] < 0 else "محايد (صفر)")
        return f"⚪ عيّنة صغيرة ({n}/{MIN_N}) — لا حكم بعد، الاتجاه الأولي {lean}"
    if r["lo"] > 0:
        return "🟢 إيجابي (بثقة تقريبية 95%)"
    if r["hi"] < 0:
        return "🔴 سلبي (بثقة تقريبية 95%)"
    return "🟡 غير حاسم — هامش الثقة يشمل الصفر، يلزم صفقات أكثر"


def pf_text(r):
    if r.get("pf") is not None:
        return f"PF {r['pf']:.2f}"
    return "PF ∞" if r.get("total_usd", 0) > 1e-9 else "PF —"


def fmt_group(label, subset):
    r = analyze(subset)
    if r["n"] == 0:
        return None
    if r["n"] < MIN_N:
        return (f"{label}: {r['n']} ⚪ عيّنة صغيرة (رابحة {r['wins']} / خاسرة {r['losses']}"
                f" / تعادل {r['flat']} | صافي {r['mean']:+.2f}%)")
    return f"{label}: {r['n']} | نجاح {r['wr']:.0f}% | صافي {r['mean']:+.2f}% | {pf_text(r)} {verdict_icon(r)}"


def section(title, rows):
    rows = [x for x in rows if x]
    return ["", f"— {title} —"] + rows if rows else []


def bucket_rows(group, fn, order, indent="  "):
    d = {}
    for t in group:
        b = fn(t)
        if b is not None:
            d.setdefault(b, []).append(t)
    return [fmt_group(f"{indent}{b}", d[b]) for b in order if b in d]


# ---------------------------------------------------------------- الأقسام
def type_block(ttype, group):
    r = analyze(group)
    lines = [SEP, f"{TYPE_LABEL[ttype]} — {r['n']} صفقة", SEP]
    if r["n"] == 0:
        lines.append("لا توجد صفقات مغلقة لهذا النوع بعد.")
        return lines, r
    lines.append(f"رابحة {r['wins']} (متوسط {r['avg_win']:+.2f}%) | خاسرة {r['losses']} (متوسط {r['avg_loss']:+.2f}%)"
                 + (f" | تعادل {r['flat']}" if r["flat"] else ""))
    lines.append(f"نجاح فعلي {r['wr']:.1f}%" + (f" | مطلوب للتعادل {r['be_wr']:.1f}%" if r["be_wr"] is not None else ""))
    lines.append(f"صافي/صفقة {r['mean']:+.2f}% (95%: {r['lo']:+.2f}% إلى {r['hi']:+.2f}%) | {pf_text(r)}")
    lines.append(f"الصافي بالدولار {r['total_usd']:+.2f}$ | أقصى تراجع {r['max_dd']:.2f}$")
    if r["avg_h"] is not None:
        lines.append(f"متوسط مدة الصفقة {r['avg_h']:.1f}س"
                     + (f" | عائد/24س على رأس المال المحجوز {r['locked_ret']:+.2f}%" if r["locked_ret"] is not None else ""))
    if r["avg_r"] is not None:
        lines.append(f"متوسط R: {r['avg_r']:+.2f}")
    reasons = " | ".join(f"{closed_reason_ar(k)} {v}"
                         for k, v in sorted(r["reasons"].items(), key=lambda kv: str(kv[0])))
    lines.append(f"طرق الإغلاق: {reasons}")
    lines.append(f"الحكم: {verdict_text(r)}")

    # SL التي اقتربت من TP1 (نحتاج max_high المحفوظ من الصفقات الجديدة فقط)
    sl_trades = [t for t in group if t.get("closed_reason") == "SL"
                 and _num(t.get("max_high")) and isinstance(t.get("tps"), list) and t["tps"]]
    if sl_trades:
        near = 0
        for t in sl_trades:
            e, tp = _num(t.get("entry")), _num(t["tps"][0])
            if e and tp and tp > e and (_num(t["max_high"]) - e) / (tp - e) >= 0.5:
                near += 1
        lines.append(f"خسائر SL التي قطعت ≥50% من الطريق لـTP1: {near} من {len(sl_trades)}")
    exp_trades = [t for t in group if t.get("closed_reason") == "EXPIRED"]
    if exp_trades:
        lines.append(f"انتهت بسقف زمني (EXPIRED): {len(exp_trades)} | متوسط عائدها "
                     f"{sum(t['_pct'] for t in exp_trades) / len(exp_trades):+.2f}%")

    lines += details_lines(ttype, group)
    return lines, r


def details_lines(ttype, group):
    out = []

    # --- العوامل البولية (تظهر فقط للصفقات التي حُفظت بها الحقول التشخيصية) ---
    rows = []
    for key, label in FLAG_KEYS:
        yes = [t for t in group if t.get(key) is True]
        no = [t for t in group if t.get(key) is False]
        if not yes and not no:
            continue
        rows.append(fmt_group(f"{label} ✔", yes))
        rows.append(fmt_group(f"{label} ✘", no))
    out += section("حسب العوامل (✔ حاضر / ✘ غائب)", rows)

    for key, labels, title in (("rsi_state", RSI_LABELS, "حسب حالة RSI"), ("bb_state", BB_LABELS, "حسب حالة بولينجر")):
        d = {}
        for t in group:
            v = t.get(key)
            if isinstance(v, bool):
                continue
            if v in labels:
                d.setdefault(labels[v], []).append(t)
        out += section(title, [fmt_group(f"  {lab}", lst) for lab, lst in d.items()])

    # --- خاص بكل نوع ---
    if ttype == "early":
        out += section("حسب مستوى الثقة", bucket_rows(group, lambda t: t.get("confidence"),
                                                       ["مؤكدة قوية", "مؤكدة", "احتمالية"]))
        combo = {}
        for t in group:
            n = sum(1 for k in ("squeeze", "accumulation", "divergence", "momentum") if t.get(k) is True)
            if n:
                combo.setdefault(f"{n} شروط", []).append(t)
        out += section("حسب عدد الشروط المتحققة", [fmt_group(f"  {k}", combo[k]) for k in sorted(combo)])
    elif ttype in ("breakout", "experimental"):
        field = "breakout_details" if ttype == "breakout" else "experimental_details"
        names = BREAKOUT_FACTORS if ttype == "breakout" else EXPERIMENTAL_FACTORS
        rows = []
        for k, label in names.items():
            lst = [t for t in group if isinstance(t.get(field), dict) and t[field].get(k) is True]
            rows.append(fmt_group(label, lst))
        out += section("حسب عوامل الجودة (الحاضرة فقط)", rows)

    # --- حالة الإطار الأعلى بالحقول الجديدة: فئات متنافية ---
    htf_lists = {"صاعد": [], "هابط": [], "محايد": [], "خطأ فحص": [],
                 "بيانات متناقضة": [], "غير مسجّلة": []}
    for t in group:
        bull, bear, err = t.get("htf_bullish"), t.get("htf_bearish"), t.get("htf_error")
        if err:
            htf_lists["خطأ فحص"].append(t)
        elif bull is True and bear is True:
            htf_lists["بيانات متناقضة"].append(t)
        elif bull is True:
            htf_lists["صاعد"].append(t)
        elif bear is True:
            htf_lists["هابط"].append(t)
        elif bull is False and bear is False:
            htf_lists["محايد"].append(t)
        else:
            htf_lists["غير مسجّلة"].append(t)
    if any(htf_lists[k] for k in ("صاعد", "هابط", "محايد", "خطأ فحص", "بيانات متناقضة")):
        out += section("حسب حالة الإطار الأعلى (HTF)",
                       [fmt_group(f"  {k}", v) for k, v in htf_lists.items() if v])

    # --- درجة الإشارة ---
    if ttype in ("breakout", "experimental"):
        out += section("حسب جودة الإشارة", bucket_rows(
            group, lambda t: (f"جودة {int(_num(t.get('score')))}/3"
                              if _num(t.get("score")) in (1.0, 2.0, 3.0) else None),
            ["جودة 1/3", "جودة 2/3", "جودة 3/3"]))
    else:
        def sb(t):
            s = _num(t.get("score"))
            if s is None:
                return None
            s = abs(s)
            return "3.5+" if s >= 3.5 else "2.5-3.49" if s >= 2.5 else "1.5-2.49" if s >= 1.5 else "<1.5"
        out += section("حسب الـ score", bucket_rows(group, sb, ["<1.5", "1.5-2.49", "2.5-3.49", "3.5+"]))

    # --- مسافة SL و TP1 (تُحسب من entry/sl/tps دائمًا، حتى للصفقات القديمة) ---
    def sl_b(t):
        e, sl = _num(t.get("entry")), _num(t.get("sl"))
        if not e or not sl:
            return None
        p = (e - sl) / e * 100
        return "<1%" if p < 1 else "1-2%" if p < 2 else "2-3%" if p < 3 else "3-5%" if p < 5 else "5%+"
    out += section("حسب مسافة وقف الخسارة (SL%)", bucket_rows(group, sl_b, ["<1%", "1-2%", "2-3%", "3-5%", "5%+"]))

    def tp_b(t):
        e = _num(t.get("entry"))
        tps = t.get("tps") if isinstance(t.get("tps"), list) else []
        tp = _num(tps[0]) if tps else None
        if not e or not tp:
            return None
        p = (tp - e) / e * 100
        return "<1.2%" if p < 1.2 else "1.2-2%" if p < 2 else "2-3%" if p < 3 else "3%+"
    out += section("حسب مسافة الهدف TP1%", bucket_rows(group, tp_b, ["<1.2%", "1.2-2%", "2-3%", "3%+"]))

    def atr_b(t):
        a = _num(t.get("atr_pct"))
        if a is None:
            return None
        return "<0.3%" if a < 0.3 else "0.3-0.6%" if a < 0.6 else "0.6-1%" if a < 1 else "1%+"
    out += section("حسب التقلب ATR%", bucket_rows(group, atr_b, ["<0.3%", "0.3-0.6%", "0.6-1%", "1%+"]))

    # --- وقت الدخول (بتوقيت الخادم = UTC على GitHub Actions) ---
    def hr_b(t):
        o = t.get("_opened")
        if not o:
            return None
        return ["00-06", "06-12", "12-18", "18-24"][o.hour // 6]
    out += section("حسب ساعة الدخول (UTC)", bucket_rows(group, hr_b, ["00-06", "06-12", "12-18", "18-24"]))

    # --- التزامن مع أنواع أخرى ---
    def conc_b(t):
        c = t.get("concurrent_signals")
        if not isinstance(c, list):
            return None
        names = [x for x in c if isinstance(x, str)]
        return "منفردة" if not names else "مع " + "+".join(
            TYPE_SHORT.get(x, x) for x in sorted(set(names)))
    d = {}
    for t in group:
        b = conc_b(t)
        if b:
            d.setdefault(b, []).append(t)
    out += section("حسب التزامن مع أنواع أخرى (نفس العملة/نفس الدورة)",
                   [fmt_group(f"  {b}", d[b]) for b in sorted(d)])
    return out


def _money(v, fmt="{:.2f}"):
    n = _num(v)
    return fmt.format(n) if n is not None else "غير معروف"


def signals_block(balance, positions):
    lines = [SEP, "📥 الإشارات المرصودة / المفوّتة", SEP]
    counters = balance.get("signal_counters") if isinstance(balance, dict) else None
    counters = counters if isinstance(counters, dict) else {}
    if counters:
        for ttype, label in TYPES:
            c = counters.get(ttype)
            if not isinstance(c, dict):
                continue
            lines.append(f"{label}: وصلت {_money(c.get('seen'), '{:.0f}')} | نُفّذت "
                         f"{_money(c.get('taken'), '{:.0f}')} | فاتت لامتلاء الشرائح "
                         f"{_money(c.get('missed_max_positions'), '{:.0f}')} | فاتت لنقص الرصيد "
                         f"{_money(c.get('missed_balance'), '{:.0f}')}")
        lines.append("(العدّادات تبدأ من لحظة تطبيق تحديث paper_trading.py فقط)")
    else:
        lines.append("لا عدّادات متاحة — إما لم تبدأ بعد أو تعذّرت قراءة الرصيد (انظر الملاحظات).")
    if isinstance(balance, dict):
        lines.append(f"الرصيد المتاح ${_money(balance.get('available'))} من "
                     f"${_money(balance.get('initial_capital'), '{:.0f}')} | ربح/خسارة محقّق "
                     f"{_money(balance.get('realized_pnl_usd'), '{:+.2f}')}$")
    else:
        lines.append("الرصيد الحالي غير معروف (ملف الرصيد غائب أو تعذّرت قراءته).")
    if positions is None:
        lines.append("🔄 عدد المفتوحة الآن غير معروف.")
    elif positions:
        by = {}
        for pos in positions:
            if isinstance(pos, dict):
                by[pos.get("type", "?")] = by.get(pos.get("type", "?"), 0) + 1
        lines.append("🔄 مفتوحة الآن: " + " | ".join(
            f"{TYPE_SHORT.get(k, k)} {v}" for k, v in by.items()))
    else:
        lines.append("🔄 لا صفقات مفتوحة الآن.")
    return lines


def combo_block(valid):
    """كل الأنواع معًا: أي تزامن يعطي أفضل نتيجة."""
    d = {}
    for t in valid:
        c = t.get("concurrent_signals")
        if not isinstance(c, list):
            continue
        combo = "+".join(TYPE_SHORT.get(x, x) for x in
                         sorted({x for x in c if isinstance(x, str)} | {t["type"]}))
        d.setdefault(combo, []).append(t)
    rows = [fmt_group(f"  {k}", v) for k, v in sorted(d.items(), key=lambda kv: -len(kv[1]))]
    return section("مزيج الأنواع المتزامنة (كل الأنواع)", rows)


def portfolios_compare_block(by_pf, balance, sub_state):
    """مقارنة المحافظ الخمس: كلها برأس مال 400$، فالمقارنة بالدولار وبالعائد على رأس المال عادلة."""
    lines = [SEP, "🏆 مقارنة المحافظ الخمس (حسب صافي الربح بالدولار)", SEP]
    rows = []
    for key, label in PORTFOLIOS:
        group = by_pf[key]
        if key == "main":
            bal = balance if isinstance(balance, dict) else {}
        else:
            entry = (sub_state or {}).get(key[4:]) if isinstance(sub_state, dict) else None
            bal = entry.get("balance") if isinstance(entry, dict) and isinstance(
                entry.get("balance"), dict) else {}
        cap = _num(bal.get("initial_capital"))
        cap = cap if cap and cap > 0 else DEFAULT_CAPITAL
        rows.append((key, label, analyze(group), cap, bal, None))
    rows.sort(key=lambda x: -(x[2]["total_usd"]) if x[2]["n"] else float("inf"))
    for i, (key, label, r, cap, bal, open_n) in enumerate(rows, 1):
        if not r["n"]:
            lines.append(f"{i}. {label}: لا صفقات مغلقة بعد")
            continue
        lines.append(f"{i}. {label} | {r['n']} | نجاح {r['wr']:.0f}% | صافي {r['mean']:+.2f}% | {pf_text(r)} | "
                     f"{r['total_usd']:+.2f}$ ({r['total_usd'] / cap * 100:+.1f}% من {cap:.0f}$) {verdict_icon(r)}")
    lines.append("")
    lines.append("(الرئيسية تتقاسم شرائحها بين كل الأنواع، أما الفرعية فمستقلة: كل نوع له رأس ماله وشرائحه)")
    lines.append(f"(حدّ الحكم {MIN_N} صفقة لكل محفظة؛ ⚪ = عيّنة صغيرة)")
    return lines


def main_portfolio_messages(valid, balance, positions):
    """التقرير الأصلي كما كان، لكن على صفقات المحفظة الرئيسية فقط."""
    if not valid:
        return ["\n".join([SEP, "💼 المحفظة الرئيسية", SEP, "لا توجد صفقات مغلقة بعد."])]
    per_type = {k: [t for t in valid if t["type"] == k] for k in TYPE_KEYS}
    results = {k: analyze(v) for k, v in per_type.items()}

    # --- مقارنة الأنواع داخل الرئيسية ---
    cmp_lines = [SEP, "💼 الرئيسية — ترتيب الأنواع (حسب صافي/صفقة)", SEP]
    ranked = sorted([k for k in TYPE_KEYS if results[k]["n"]], key=lambda k: -results[k]["mean"])
    for i, k in enumerate(ranked, 1):
        r = results[k]
        lr = f" | {r['locked_ret']:+.2f}%/24س" if r["locked_ret"] is not None else ""
        cmp_lines.append(f"{i}. {TYPE_LABEL[k]} {r['n']} | نجاح {r['wr']:.0f}% | صافي {r['mean']:+.2f}% | "
                         f"{pf_text(r)} | {r['total_usd']:+.2f}${lr} {verdict_icon(r)}")
    solid = [k for k in ranked if results[k]["n"] >= MIN_N]
    if solid:
        best = solid[0]
        cmp_lines.append("")
        cmp_lines.append(f"الأفضل (بين الأنواع ذات عيّنة كافية): {TYPE_LABEL[best]} — {verdict_text(results[best])}")
    else:
        cmp_lines.append("")
        cmp_lines.append(f"⚪ لا نوع وصل {MIN_N} صفقة بعد — الترتيب أعلاه اتجاه أولي وليس حكمًا.")
    if len(solid) >= 2:
        a, b = results[solid[0]], results[solid[1]]
        if a["lo"] <= b["hi"]:
            cmp_lines.append("ملاحظة: هوامش الثقة للنوعين الأوّلين متداخلة — الفرق بينهما غير مؤكد إحصائيًا.")
    cmp_lines.append("(%/24س = عائد على رأس المال المحجوز؛ يعاقب النوع الذي يحبس الشرائح طويلًا)")

    all_lines, _ = type_block_all(valid)
    messages = ["\n".join(cmp_lines)]
    for k in TYPE_KEYS:
        if per_type[k]:
            lines, _ = type_block(k, per_type[k])
            lines[1] = f"💼 الرئيسية — {lines[1]}"
            messages.append("\n".join(lines))
    messages.append("\n".join(all_lines + combo_block(valid)))
    messages.append("\n".join(signals_block(balance, positions)))
    return messages


def sub_portfolio_message(ttype, group, sub_entry):
    """تقرير محفظة نوع واحد المستقلة: حالتها + نفس التحليل التفصيلي للنوع."""
    lines, r = type_block(ttype, group)
    lines[1] = f"محفظة {TYPE_LABEL[ttype]} المستقلة — {r['n']} صفقة مغلقة"
    status = []
    if isinstance(sub_entry, dict):
        bal = sub_entry.get("balance") if isinstance(sub_entry.get("balance"), dict) else {}
        pos = sub_entry.get("positions")
        status.append(f"الرصيد المتاح ${_money(bal.get('available'))} من "
                      f"${_money(bal.get('initial_capital'), '{:.0f}')} | ربح/خسارة محقّق "
                      f"{_money(bal.get('realized_pnl_usd'), '{:+.2f}')}$ | مفتوحة الآن "
                      f"{len(pos) if isinstance(pos, list) else 'غير معروف'}")
        counters = bal.get("signal_counters") if isinstance(bal.get("signal_counters"), dict) else {}
        c = counters.get(ttype)
        if isinstance(c, dict):
            status.append(f"الإشارات: وصلت {_money(c.get('seen'), '{:.0f}')} | نُفّذت "
                          f"{_money(c.get('taken'), '{:.0f}')} | فاتت لامتلاء الشرائح "
                          f"{_money(c.get('missed_max_positions'), '{:.0f}')} | فاتت لنقص الرصيد "
                          f"{_money(c.get('missed_balance'), '{:.0f}')}")
    else:
        status.append("⚪ لا حالة محفوظة لهذه المحفظة (لم تبدأ بعد أو تعذّرت قراءتها).")
    lines[3:3] = status
    return "\n".join(lines)


def build_messages(trades, notes, balance, positions, since=None, sub_state=None, only=None):
    """only: None = كل المحافظ الخمس، أو 'main' / اسم نوع (official/early/breakout/experimental)."""
    stats = {}
    valid = prep(trades, since, stats)
    by_pf = {key: [t for t in valid if t["_pf"] == key] for key in PORTFOLIO_KEYS}
    n_sub = sum(len(by_pf[k]) for k in PORTFOLIO_KEYS if k != "main")
    title = "📊 تقرير المحافظ الوهمية الخمس" if only is None else "📊 تقرير محفظة وهمية واحدة"
    head = [title,
            f"الصفقات المغلقة القابلة للحساب: {len(valid)} (رئيسية {len(by_pf['main'])} + فرعية {n_sub})"
            + (f" (المغلقة منذ {since:%Y-%m-%d %H:%M} شاملًا)" if since else ""),
            f"حدّ الحكم: {MIN_N} صفقة لكل مجموعة"]
    excluded = []
    if stats.get("type"):
        excluded.append(f"{stats['type']} لنوع غير معروف")
    if stats.get("portfolio"):
        excluded.append(f"{stats['portfolio']} لمحفظة غير معروفة")
    if stats.get("no_pnl"):
        excluded.append(f"{stats['no_pnl']} بلا ربح قابل للحساب")
    if stats.get("since"):
        excluded.append(f"{stats['since']} قبل لحظة since أو بلا تاريخ إغلاق")
    if excluded:
        head.append("⚠️ مستبعدة من كل الأرقام: " + "، ".join(excluded))
    if stats.get("size_defaulted"):
        head.append(f"ملاحظة: {stats['size_defaulted']} صفقة بلا حجم صالح حُسبت بالحجم الافتراضي {DEFAULT_SIZE:.0f}$")
    if stats.get("backfilled"):
        head.append(f"ملاحظة: {stats['backfilled']} صفقة موسومة معدّلة بأثر رجعي "
                    f"(market_regime_backfilled) — محسوبة كغيرها")
    if not valid:
        return ["\n".join(head + ["لا توجد صفقات مغلقة بعد."])]

    messages = ["\n".join(head)]
    if only is None:
        messages.append("\n".join(portfolios_compare_block(by_pf, balance, sub_state)))
    if only in (None, "main"):
        messages.extend(main_portfolio_messages(by_pf["main"], balance, positions))
    for k in TYPE_KEYS:
        if only in (None, k):
            messages.append(sub_portfolio_message(k, by_pf[f"sub_{k}"],
                                              sub_state.get(k) if isinstance(sub_state, dict) else None))
    messages.append("\n".join(["ملاحظات:", *[f"- {n}" for n in notes],
                               "- الأرقام مبنية على الصفقات المغلقة فقط، والهامش الإحصائي تقريبي.",
                               "- الصفقات بلا حقل portfolio تُحسب للمحفظة الرئيسية؛ الفرعية تحمل sub_<النوع>.",
                               "- الحقول التشخيصية (العوامل/التزامن/ATR) تظهر فقط للصفقات المفتوحة بعد تطبيق التحديث."]))
    return messages


def type_block_all(valid):
    r = analyze(valid)
    lines = [SEP, f"📊 الكل — {r['n']} صفقة", SEP,
             f"نجاح {r['wr']:.1f}% | صافي/صفقة {r['mean']:+.2f}% (95%: {r['lo']:+.2f}% إلى {r['hi']:+.2f}%) | {pf_text(r)}",
             f"الصافي بالدولار {r['total_usd']:+.2f}$ | أقصى تراجع {r['max_dd']:.2f}$",
             f"الحكم: {verdict_text(r)}"]
    return lines, r


# ---------------------------------------------------------------- تيليجرام
def _split(text, limit=3800):
    if len(text) <= limit:
        return [text]
    parts, cur = [], ""
    lines = []
    for line in text.split("\n"):
        while len(line) > limit:
            lines.append(line[:limit])
            line = line[limit:]
        lines.append(line)
    for line in lines:
        if cur and len(cur) + len(line) + 1 > limit:
            parts.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        parts.append(cur)
    return parts


def send_telegram(messages):
    """يرجع عدد الأجزاء الفاشلة؛ الفشل لا يُبتلع برمز خروج صفري."""
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("ℹ️ PAPER_TELEGRAM_TOKEN/CHAT_ID غير موجودين — الاكتفاء بالطباعة.")
        return 0
    failures = 0
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    for msg in messages:
        for part in _split(msg):
            try:
                resp = requests.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": part}, timeout=15)
                if resp.status_code != 200:
                    failures += 1
                    print(f"⚠️ تيليجرام رفض الرسالة ({resp.status_code}): "
                          f"{_redact_secrets(resp.text[:200])}")
            except Exception as e:
                failures += 1
                print("تعذّر الإرسال عبر تيليجرام:", _safe_error(e))
    return failures


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", type=str, default=None,
                    help="فقط الصفقات المغلقة بعد هذا الوقت 'YYYY-MM-DD HH:MM:SS' (مثلاً لحظة Reset)")
    ap.add_argument("--portfolio", choices=["main"] + TYPE_KEYS, default=None,
                    help="محفظة واحدة فقط بدل الخمس: main أو اسم النوع (تقرير المحفظة الفرعية له)")
    args = ap.parse_args()
    since = _parse(args.since) if args.since else None
    if args.since and since is None:
        print("❌ صيغة --since غير صحيحة، المطلوب: 'YYYY-MM-DD HH:MM:SS'", file=sys.stderr)
        return 2
    try:
        trades, notes, balance, positions, sub_state = load_all()
    except DataError as e:
        print(f"❌ {_redact_secrets(e)}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"❌ فشل غير متوقع: {_safe_error(e)}", file=sys.stderr)
        return 1
    print("📥 مصدر البيانات: Gist المحفظة الوهمية (النشط + كل الأرشيف)")
    for n in notes:
        print(f"   - {n}")
    print(f"   إجمالي المحمَّل: {len(trades)} صفقة\n")

    messages = build_messages(trades, notes, balance, positions, since, sub_state, args.portfolio)
    print("\n\n".join(messages))
    return 1 if send_telegram(messages) else 0


if __name__ == "__main__":
    sys.exit(main())
