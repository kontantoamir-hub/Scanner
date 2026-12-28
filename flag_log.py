#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
flag_log.py — تسجيل «الأعلام»: المرشحون القريبون من الإشارة ومصيرهم كل دورة.

الغرض قياسي بحت: بعد تصفير 15 ديسمبر 2026 لا يكفي تسجيل الصفقات التي
دخلت، بل يلزم معرفة من كان قريبًا ورُفض ولماذا، حتى يمكن الحكم لاحقًا على
تشديد شرط أو تخفيفه (مثل المبكرة 2 من 4) وقياس أثر بوابات مثل نظام السوق
والإطار الأعلى والربح الأدنى، بدل التخمين من الصفقات المنفذة وحدها.

ضمانات:
  - لا يغيّر أي قرار: يقرأ نتائج المسح وقوائم الأهلية وقوائم «الجديد» فقط.
  - يُحفظ في flag_log.json داخل Gist الرئيسي نفسه (GIST_TOKEN/GIST_ID من
    البيئة)، قائمة سجلات متراكمة بسقف MAX_RECORDS (الأحدث يبقى).
  - القراءة كاملة بمعالجة الاقتطاع عبر raw_url؛ الملف التالف أو الفارغ أو
    غير القائمة يرفع استثناءً ولا يُكتب فوقه أبدًا.
  - لا أسرار في السجلات: حقول رقمية ورموز أسباب ثابتة فقط، وكل نص خطأ
    يُنقّى من قيم الأسرار المعروفة وأنماطها قبل الطباعة.
  - عتبة القرب (حتى لا يُسجَّل كل السوق كل ربع ساعة):
      official:     الدرجة >= 0.5 (ضمن نقطة واحدة من عتبة 1.5)
      early:        محفز موجود (انضغاط مفلتر بالاتجاه أو تراكم صامت)
      breakout:     اختراق مكتشف (breakout) ولو رفضته الجودة/الخطة
      experimental: المحفز التجريبي منطلق (experimental) ولو رفضته خطة/بوابة
    المقبول فعليًا (في قائمة الجديد) يُسجَّل دائمًا مهما كانت درجته.

رموز أسباب الرفض ثابتة وقصيرة: score_low, no_vol_confirm, atr_low,
not_persistent, ranging, near_resistance, htf_bearish, htf_unchecked,
htf_not_aligned, min_profit, adaptive, regime, already_alerted,
already_open, stale_entry, strong_already, gate_score_high, no_trigger,
no_confidence, no_plan, divergence.
"""

import datetime as dt
import json
import math
import os
import re

import requests

FLAG_FILE = "flag_log.json"
MAX_RECORDS = 5000
OFFICIAL_NEAR_SCORE = 0.5
OFFICIAL_MIN_SCORE = 1.5
MIN_ATR_PCT = 0.08
TYPES = ("official", "early", "breakout", "experimental", "official_v2", "early_v2")


# ------------------------------------------------------------------ تنقية
def _redact(value):
    text = "" if value is None else str(value)
    secrets = set()
    for name, val in os.environ.items():
        if isinstance(val, str) and len(val.strip()) >= 8 and re.search(
                r"(TOKEN|SECRET|PASSWORD|KEY|CHAT_ID|GIST_ID)", name):
            secrets.add(val.strip())
    for secret in sorted(secrets, key=len, reverse=True):
        text = text.replace(secret, "***")
    text = re.sub(r"(bot)\d{6,}:[A-Za-z0-9_-]{20,}", r"\1***", text)
    text = re.sub(r"(?i)(authorization\s*[:=]\s*(?:token|bearer)\s+)\S+", r"\1***", text)
    text = re.sub(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b", "***", text)
    return text


def _safe_error(exc):
    return _redact(f"{type(exc).__name__}: {exc}")[:300]


def _num(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return round(out, 6) if math.isfinite(out) else None


# ------------------------------------------------------------------ بناء السجلات
def _htf_reasons(r, strict):
    """أسباب الإطار الأعلى: الصارم (انفجار/تجريبية) يشترط توافقًا شرائيًا مؤكدًا،
    وغير الصارم (رسمية/مبكرة) يشترط فحصًا تمّ وألا يكون هابطًا صارمًا."""
    if not r.get("htf_checked"):
        return ["htf_unchecked"]
    if r.get("htf_bearish") is True:
        return ["htf_bearish"]
    if strict and r.get("htf_aligned") is not True:
        return ["htf_not_aligned"]
    return []


def _gate_reasons(r, signal_type, ctx):
    """أسباب رفض الأهلية لنوع واحد، بمحاكاة شروط scanner.py نفسها دون تغييرها.
    ctx يحمل دوال الماسح (adaptive_pass/regime_allows/meets_min_profit) حتى لا
    تنحرف الأسباب عن القرار الفعلي عند تغيّر تلك الدوال."""
    reasons = []
    strong_symbols = ctx.get("strong_symbols") or set()
    # النسختان الظليتان بنفس بوابات أصليهما زائد بوابة واحدة لكل منهما
    base_type = {"official_v2": "official", "early_v2": "early"}.get(signal_type, signal_type)
    if base_type != "official" and r.get("symbol") in strong_symbols:
        reasons.append("strong_already")
    if (_num(r.get("atr_pct")) or 0) < MIN_ATR_PCT:
        reasons.append("atr_low")

    if base_type == "official":
        if (_num(r.get("score")) or 0) < OFFICIAL_MIN_SCORE:
            reasons.append("score_low")
        if not r.get("vol_confirm"):
            reasons.append("no_vol_confirm")
        if not r.get("persistent"):
            reasons.append("not_persistent")
        if r.get("ranging"):
            reasons.append("ranging")
        if r.get("near_resistance"):
            reasons.append("near_resistance")
        if r.get("divergence"):
            reasons.append("divergence")
        reasons += _htf_reasons(r, strict=False)
        if not ctx["meets_min_profit"](r.get("entry"), r.get("tps")):
            reasons.append("min_profit")
        if ctx.get("official_use_adaptive") and not ctx["adaptive_pass"](r, "official"):
            reasons.append("adaptive")
        if ctx.get("official_use_regime") and not ctx["regime_allows"](
                r, "official", ctx.get("market_regime")):
            reasons.append("regime")
    elif base_type == "early":
        if (_num(r.get("early_gate_score", r.get("score"))) or 0) >= OFFICIAL_MIN_SCORE:
            reasons.append("gate_score_high")
        if not (r.get("squeeze_trend_filtered") or r.get("accumulation")):
            reasons.append("no_trigger")
        reasons += _htf_reasons(r, strict=False)
        if r.get("early_confidence") is None:
            reasons.append("no_confidence")
        if r.get("early_entry") is None:
            reasons.append("no_plan")
        elif not ctx["meets_min_profit"](r.get("early_entry"), r.get("early_tps")):
            reasons.append("min_profit")
        if not ctx["adaptive_pass"](r, "early"):
            reasons.append("adaptive")
        if not ctx["regime_allows"](r, "early", ctx.get("market_regime")):
            reasons.append("regime")
    else:  # breakout / experimental
        entry = r.get(f"{signal_type}_entry")
        if entry is None:
            reasons.append("no_plan")
        reasons += _htf_reasons(r, strict=True)
        if entry is not None and not ctx["meets_min_profit"](
                entry, r.get(f"{signal_type}_tps")):
            reasons.append("min_profit")
        if not ctx["adaptive_pass"](r, signal_type):
            reasons.append("adaptive")
        if not ctx["regime_allows"](r, signal_type, ctx.get("market_regime")):
            reasons.append("regime")
    if signal_type == "official_v2":
        atr = _num(r.get("atr_pct"))
        if atr is None or atr >= 3.0:
            reasons.append("atr_cap_3")
    elif signal_type == "early_v2":
        ratio = _num(r.get("vol_ratio"))
        if ratio is None or ratio <= 1.0:
            reasons.append("vol_ratio_low")
    # إزالة تكرار مع حفظ الترتيب
    return list(dict.fromkeys(reasons))


# مكوّنات الدرجة والمؤشرات كما هي في نتيجة الماسح، للتسجيل القياسي فقط:
# بها يُعرف لاحقًا أي مؤشر ارتبط بالفوز وأيها بالخسارة. لا قرار يقرؤها.
INDICATOR_FIELDS = (
    "rsi", "rsi_state", "macd_bull", "macd_hist", "ema_diff_pct",
    "bb_state", "bb_pos", "vol_confirm", "vol_ratio", "trend_up",
    "momentum_agree", "adx", "plus_di", "minus_di", "di_confirm",
    "ranging", "obv_confirm", "divergence", "near_resistance",
    "extended", "persistent", "squeeze", "squeeze_trend_filtered",
    "accumulation", "momentum", "mfi", "htf_aligned",
    "breakout_score", "experimental_score", "early_confidence",
    "early_gate_score",
)
INDICATOR_DETAIL_FIELDS = ("breakout_details", "experimental_details")


def _indicators(r):
    """ينسخ مكوّنات الدرجة من نتيجة الماسح بقيم منقّاة (رقم/منطقي فقط).
    الحقل الغائب أو الفاسد يُتخطى، فلا يكسر التسجيلَ نتيجةٌ قديمة الشكل."""
    out = {}
    for key in INDICATOR_FIELDS:
        value = r.get(key)
        if isinstance(value, bool):
            out[key] = value
        elif _num(value) is not None:
            out[key] = _num(value)
    for key in INDICATOR_DETAIL_FIELDS:
        details = r.get(key)
        if isinstance(details, dict):
            clean = {k: v for k, v in details.items()
                     if isinstance(v, bool) or _num(v) is not None}
            out[key] = {k: (v if isinstance(v, bool) else _num(v))
                        for k, v in clean.items()}
    return out


def _is_near(r, signal_type):
    if signal_type in ("official", "official_v2"):
        return (_num(r.get("score")) or 0) >= OFFICIAL_NEAR_SCORE
    if signal_type in ("early", "early_v2"):
        return bool(r.get("squeeze_trend_filtered") or r.get("accumulation"))
    if signal_type == "breakout":
        return bool(r.get("breakout"))
    return bool(r.get("experimental"))


def build_records(results, eligible, fresh, ctx, now=None):
    """يبني سجلات الدورة. eligible/fresh: قاموس نوع -> قائمة نتائج.
    المقبول = في fresh (سيُفتح/يُنبَّه). المؤهل غير الجديد رُفض لاحقًا:
    already_alerted أو already_open أو stale_entry (ما بقي بعد استبعاد الأولين
    هو فلتر السعر الطازج). غير المؤهل القريب تُحسب أسباب بواباته."""
    ts = now or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    prev_alerted = ctx.get("prev_alerted") or set()
    open_keys = {(p.get("symbol"), p.get("type", "official"))
                 for p in (ctx.get("open_positions") or []) if isinstance(p, dict)}
    eligible_ids = {t: {id(r) for r in eligible.get(t, [])} for t in TYPES}
    fresh_ids = {t: {id(r) for r in fresh.get(t, [])} for t in TYPES}
    records = []
    for r in results or []:
        if not isinstance(r, dict) or not r.get("symbol"):
            continue
        for signal_type in TYPES:
            accepted = id(r) in fresh_ids[signal_type]
            if not accepted and not _is_near(r, signal_type):
                continue
            if accepted:
                reasons = []
            elif signal_type in (ctx.get("frozen_types") or ()) \
                    and id(r) in eligible_ids[signal_type]:
                # مؤهلة لكن نوعها مجمّد بقرار 28 ديسمبر 2026: تُسجَّل
                # بمؤشراتها ولا تُفتح ولا يُنبَّه عنها
                reasons = ["frozen"]
            elif id(r) in eligible_ids[signal_type]:
                if ctx["engine_key"](r["symbol"], signal_type) in prev_alerted:
                    reasons = ["already_alerted"]
                elif (r["symbol"], signal_type) in open_keys:
                    reasons = ["already_open"]
                else:
                    reasons = ["stale_entry"]
            else:
                reasons = _gate_reasons(r, signal_type, ctx)
                if not reasons:
                    # اجتاز البوابات في حسابنا ولم يدخل الأهلية: سبب غير مرئي
                    # لنا (تغيّر شرط في الماسح) — يُوسم صراحة بدل ادعاء قبول.
                    reasons = ["unknown_gate"]
            rr_key = {"official": "rr", "official_v2": "rr",
                      "early_v2": "early_rr"}.get(signal_type, f"{signal_type}_rr")
            records.append({
                "ts": ts,
                "symbol": r["symbol"],
                "type": signal_type,
                "accepted": accepted,
                "reasons": reasons,
                "score": _num(r.get("score")),
                "atr_pct": _num(r.get("atr_pct")),
                "rr": _num(r.get(rr_key)),
                "market_regime": ctx.get("market_regime"),
                "indicators": _indicators(r),
            })
    return records


# ------------------------------------------------------------------ حفظ في Gist
def _headers(token):
    return {"Authorization": f"token {token}",
            "Accept": "application/vnd.github+json"}


def _read_existing(gist_id, token, session=requests):
    """يقرأ flag_log.json كاملًا. غيابه يرجع []؛ تلفه/اقتطاعه بلا سبيل يرفع."""
    try:
        resp = session.get(f"https://api.github.com/gists/{gist_id}",
                           headers=_headers(token), timeout=20)
        resp.raise_for_status()
        payload = resp.json()
    except Exception as e:
        raise RuntimeError(f"تعذّرت قراءة Gist: {_safe_error(e)}") from e
    files = payload.get("files") if isinstance(payload, dict) else None
    if not isinstance(files, dict):
        raise RuntimeError("رد Gist بلا قاموس ملفات صالح")
    if FLAG_FILE not in files:
        return []
    entry = files[FLAG_FILE]
    if not isinstance(entry, dict):
        raise RuntimeError(f"{FLAG_FILE}: بيانات الملف غير صالحة")
    content, size = entry.get("content"), entry.get("size") or 0
    if not entry.get("truncated") and isinstance(content, str) and content:
        if not size or len(content.encode("utf-8")) >= size:
            text = content
        else:
            text = None
    else:
        text = None
    if text is None:
        raw_url = entry.get("raw_url")
        if not raw_url:
            raise RuntimeError(f"{FLAG_FILE}: محتوى مقتطع/فارغ ولا raw_url لقراءته كاملًا")
        try:
            raw = session.get(raw_url, headers=_headers(token), timeout=30)
            raw.raise_for_status()
            raw.encoding = "utf-8"
            text = raw.text
        except Exception as e:
            raise RuntimeError(f"{FLAG_FILE}: فشلت القراءة الكاملة: {_safe_error(e)}") from e
        if size and len(text.encode("utf-8")) < size:
            raise RuntimeError(f"{FLAG_FILE}: المحتوى المجلوب أقصر من الحجم المعلن")
    if not text.strip():
        raise RuntimeError(f"{FLAG_FILE}: موجود لكنه فارغ — لن يُعامل كأنه غير موجود")
    try:
        data = json.loads(text)
    except Exception as e:
        raise RuntimeError(f"{FLAG_FILE}: JSON تالف — لن يُكتب فوقه: {_safe_error(e)}") from e
    if not isinstance(data, list) or any(not isinstance(x, dict) for x in data):
        raise RuntimeError(f"{FLAG_FILE}: المحتوى ليس قائمة سجلات — لن يُكتب فوقه")
    return data


def append_records(records, gist_id=None, token=None, session=requests,
                   max_records=MAX_RECORDS):
    """يضيف سجلات الدورة بسقف max_records (الأحدث يبقى). يرجع عدد المحفوظ.
    بلا إعداد Gist يرفع RuntimeError ليقرر المستدعي (الماسح يحذّر ويكمل)."""
    if gist_id is None:
        gist_id = (os.environ.get("GIST_ID") or "").strip()
    if token is None:
        token = (os.environ.get("GIST_TOKEN") or "").strip()
    if not gist_id or not token:
        raise RuntimeError("GIST_TOKEN/GIST_ID غير موجودين — تخطّي تسجيل الأعلام")
    if not records:
        return 0
    existing = _read_existing(gist_id, token, session=session)
    merged = (existing + list(records))[-max_records:]
    body = {"files": {FLAG_FILE: {"content": json.dumps(merged, ensure_ascii=False)}}}
    try:
        resp = session.patch(f"https://api.github.com/gists/{gist_id}",
                             headers=_headers(token), json=body, timeout=30)
        resp.raise_for_status()
        files = resp.json().get("files") or {}
    except Exception as e:
        raise RuntimeError(f"فشلت كتابة {FLAG_FILE}: {_safe_error(e)}") from e
    if FLAG_FILE not in files:
        raise RuntimeError(f"رد كتابة بلا تأكيد لوجود {FLAG_FILE}")
    return len(records)


def log_flags(results, eligible, fresh, ctx, session=requests):
    """نقطة الدخول من الماسح: يبني ويحفظ، ويرجع عدد السجلات المضافة."""
    records = build_records(results, eligible, fresh, ctx)
    return append_records(records, session=session)
