#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
analyze_flags.py — يحوّل flag_log.json إلى حكم: أي بوابة تُضيّق القمع، وأي فرصة
قريبة كانت ستدخل لو خُفِّف شرط واحد، وكيف ينتهي ما قُبل فعلًا.

ويحل مشكلة ثانية بصمت: سجل الأعلام في Gist محدود بسقف (MAX_RECORDS في
flag_log.py)، فتاريخه يُقصّ. مع --archive يحفظ نسخة تراكمية عندك على القرص
(JSONL بلا تكرار)، فتصير عندك سلسلة طويلة مهما قصّ الـGist.

الاستخدام:
    python analyze_flags.py                        # تحليل مباشر من Gist
    python analyze_flags.py --archive flags.jsonl  # + حفظ تراكمي وتحديثه
    python analyze_flags.py --csv reasons.csv      # + ملف CSV
    python analyze_flags.py --flags log.json --trades trades.json   # بلا شبكة

يحتاج GIST_ID و GIST_TOKEN من البيئة لقراءة الـGist.

كيف تقرأ التقرير:

1) القمع: كم مرشحًا قبله كل نوع وكم رُفض. نوع يُرفض 95% من مرشحيه يعني بوابة
   واحدة ضيقة، والسطر التالي يقول أي بوابة.

2) أسباب الرفض: مرتّبة بعدد المرات، وأهم عمود هو "وحيد" = كم مرة كان هذا السبب
   المانع الوحيد. هؤلاء المرشحون الذين يدخلون لو خفّفت هذا الشرط وحده. هذي أهم
   خانة في التقرير كله.

3) حسب نظام السوق: أي بوابة تلدغ أكثر في سوق صاعد وأيها في عرضي.

4) المقبولون ونتائجهم: كل سجل مقبول يُطابق صفقة مغلقة بنفس الرمز والنوع ووقت قريب؛
   فتعرف نسبة نجاح ما دخل فعلًا. "بلا صفقة" = لم تُفتح (امتلاء محفظة أو رصيد).

حدود يجب أن تعرفها: سجل الرفض لا يحمل نتيجة لأن الصفقة لم تُفتح، فلا سكربت يستطيع
القول "لو دخلت لربحت". التقرير يقيس أين يُضيّق القمع، لا أي بوابة خاطئة.
"""

import argparse
import csv
import datetime as dt
import json
import os
import sys
from collections import Counter, defaultdict

try:
    import requests
except ImportError:
    requests = None

TYPES = ("official", "early", "breakout", "experimental", "official_v2", "early_v2")

AR_REASON = {
    "score_low": "الدرجة أقل من العتبة",
    "no_vol_confirm": "بلا تأكيد حجم",
    "atr_low": "تقلب ATR ضعيف",
    "not_persistent": "غير مستمر",
    "ranging": "سوق عرضي",
    "near_resistance": "قريب من مقاومة",
    "htf_bearish": "الفريم الأعلى هابط",
    "htf_unchecked": "الفريم الأعلى لم يُفحص",
    "htf_not_aligned": "الفريم الأعلى غير متوافق",
    "min_profit": "هدف أقل من الحد الأدنى",
    "adaptive": "المحرك التكيفي",
    "regime": "سياسة نظام السوق",
    "already_alerted": "أُرسل سابقًا",
    "already_open": "صفقة مفتوحة بنفس النوع",
    "stale_entry": "سعر الدخول شاخ",
    "strong_already": "سبقته إشارة رسمية",
    "gate_score_high": "درجته عالية (ليس مبكرًا)",
    "no_trigger": "بلا محفز",
    "no_confidence": "بلا تصنيف ثقة",
    "no_plan": "بلا خطة صالحة",
    "divergence": "انحراف صعودي",
    "unknown_gate": "بوابة غير مرئية",
}

AR_TYPE = {"official": "رسمية", "early": "مبكرة",
           "breakout": "انفجار", "experimental": "تجريبية",
           "official_v2": "رسمية-2", "early_v2": "مبكرة-2"}


# ------------------------------------------------------------------ قراءة
def _env(key, default=None):
    return (os.environ.get(key) or "").strip() or default


def _headers(token):
    return {"Authorization": f"token {token}",
            "Accept": "application/vnd.github+json"}


def _gist_json(url, token):
    resp = requests.get(url, headers=_headers(token), timeout=30)
    resp.raise_for_status()
    return resp.json()


def _gist_files(gist_id, token):
    data = _gist_json(f"https://api.github.com/gists/{gist_id}", token)
    files = data.get("files")
    if not isinstance(files, dict):
        raise SystemExit("رد Gist بلا قاموس ملفات")
    return files


def _file_text(entry, token):
    content, size = entry.get("content"), entry.get("size") or 0
    if not entry.get("truncated") and isinstance(content, str):
        if not size or len(content.encode("utf-8")) >= size:
            return content
    raw_url = entry.get("raw_url")
    if not raw_url:
        raise SystemExit("ملف مقتطع بلا raw_url")
    resp = requests.get(raw_url, headers=_headers(token), timeout=60)
    resp.raise_for_status()
    resp.encoding = "utf-8"
    return resp.text


def load_flags(args):
    if args.flags:
        with open(args.flags, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    else:
        gist_id, token = _env("GIST_ID"), _env("GIST_TOKEN")
        if not gist_id or not token:
            raise SystemExit("GIST_ID/GIST_TOKEN غير موجودين. مرّر --flags ملفًا محليًا.")
        entry = _gist_files(gist_id, token).get("flag_log.json")
        if not entry:
            raise SystemExit("flag_log.json غير موجود في الـGist بعد — شغّل المسح أولًا.")
        data = json.loads(_file_text(entry, token))
    if not isinstance(data, list):
        raise SystemExit("سجل الأعلام ليس قائمة")
    return [r for r in data if isinstance(r, dict)]


def load_trades(args):
    if args.trades:
        with open(args.trades, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, list) else []
    gist_id, token = _env("GIST_ID"), _env("GIST_TOKEN")
    if not gist_id or not token:
        return []
    files = _gist_files(gist_id, token)
    trades = []
    entry = files.get("closed_trades.json")
    if entry:
        try:
            trades.extend(json.loads(_file_text(entry, token)) or [])
        except Exception as e:
            print(f"⚠️ تعذّرت قراءة closed_trades.json: {e}")
    chain = []
    chain_entry = files.get("archive_gists_chain.json")
    if chain_entry:
        try:
            chain = json.loads(_file_text(chain_entry, token)) or []
        except Exception:
            chain = []
    for gid in chain:
        try:
            gfiles = files if gid == gist_id else _gist_files(gid, token)
        except Exception as e:
            print(f"⚠️ تعذّر جلب أرشيف {gid}: {e}")
            continue
        for name in sorted(n for n in gfiles if n.startswith("closed_trades_archive_")):
            try:
                trades.extend(json.loads(_file_text(gfiles[name], token)) or [])
            except Exception as e:
                print(f"⚠️ تعذّرت قراءة {name}: {e}")
    return [t for t in trades if isinstance(t, dict)]


# ------------------------------------------------------------------ أرشيف محلي
def record_key(rec):
    return (str(rec.get("ts", "")), str(rec.get("symbol", "")), str(rec.get("type", "")))


def archive_merge(path, records):
    """يضيف السجلات الجديدة إلى ملف تراكمي عند المستخدم، بلا تكرار."""
    known = set()
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    known.add(record_key(json.loads(line)))
                except Exception:
                    continue
    added = 0
    with open(path, "a", encoding="utf-8") as fh:
        for rec in records:
            key = record_key(rec)
            if key in known:
                continue
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            known.add(key)
            added += 1
    return added


def load_archive(path):
    out = []
    if not os.path.exists(path):
        return out
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except Exception:
                continue
    return out


# ------------------------------------------------------------------ مطابقة
def parse_ts(value):
    if not isinstance(value, str):
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return dt.datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    return None


def match_outcomes(records, trades, window_hours=48):
    opened = defaultdict(list)
    for t in trades:
        ts = parse_ts(t.get("opened_at")) if isinstance(t, dict) else None
        if ts is None:
            continue
        opened[(t.get("symbol"), t.get("type", "official"))].append((ts, t))
    for key in opened:
        opened[key].sort(key=lambda x: x[0])

    matched, used = {}, set()
    for rec in records:
        if not rec.get("accepted"):
            continue
        ts = parse_ts(rec.get("ts"))
        if ts is None:
            continue
        for ots, trade in opened.get((rec.get("symbol"), rec.get("type")), []):
            tid = id(trade)
            if tid in used:
                continue
            if abs((ots - ts).total_seconds()) <= window_hours * 3600:
                matched[id(rec)] = trade
                used.add(tid)
                break
    return matched


def trade_pnl(trade):
    for key in ("net_pnl_pct", "pnl_pct", "profit_pct"):
        value = trade.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    try:
        entry, exit_p = float(trade.get("entry")), float(trade.get("exit_price"))
    except (TypeError, ValueError):
        return None
    return (exit_p / entry - 1) * 100 - 0.2 if entry > 0 else None


# ------------------------------------------------------------------ التقرير
def report(records, trades, csv_path=None):
    if not records:
        raise SystemExit("لا سجلات. تأكد من flag_log.json أو من --archive.")

    funnel = defaultdict(lambda: {"accepted": 0, "rejected": 0})
    reasons = defaultdict(Counter)
    sole = defaultdict(Counter)
    by_regime = defaultdict(Counter)
    for rec in records:
        stype = rec.get("type")
        if stype not in TYPES:
            continue
        if rec.get("accepted"):
            funnel[stype]["accepted"] += 1
            continue
        funnel[stype]["rejected"] += 1
        rs = [r for r in (rec.get("reasons") or []) if isinstance(r, str)]
        for reason in dict.fromkeys(rs):
            reasons[stype][reason] += 1
            by_regime[(stype, rec.get("market_regime") or "unknown")][reason] += 1
        if len(set(rs)) == 1:
            sole[stype][rs[0]] += 1

    print(f"\nسجلات: {len(records)}   |   صفقات مغلقة: {len(trades)}")

    print("\n=== 1) القمع ===")
    for stype in TYPES:
        d = funnel.get(stype)
        if not d:
            continue
        total = d["accepted"] + d["rejected"]
        rate = d["accepted"] / total * 100 if total else 0
        print(f"{AR_TYPE[stype]:<10} مقبول {d['accepted']:>6} | مرفوض {d['rejected']:>7} | "
              f"قبول {rate:5.1f}%")

    print("\n=== 2) أسباب الرفض (وحيد = السبب المانع الوحيد) ===")
    for stype in TYPES:
        if not reasons.get(stype):
            continue
        total = sum(reasons[stype].values())
        print(f"\n[{AR_TYPE[stype]}]")
        for reason, count in reasons[stype].most_common(12):
            share = count / total * 100 if total else 0
            print(f"  {AR_REASON.get(reason, reason)[:30]:<32} {count:>6} ({share:4.1f}%)"
                  f" | وحيد {sole[stype].get(reason, 0):>5}")

    print("\n=== 3) أي بوابة تلدغ حسب نظام السوق (أعلى ثلاث) ===")
    for (stype, regime), counter in sorted(by_regime.items()):
        top = ", ".join(f"{AR_REASON.get(r, r)}={c}" for r, c in counter.most_common(3))
        print(f"  {AR_TYPE.get(stype, stype):<10} {regime:<14} {top}")

    print("\n=== 4) المقبولون ونتائجهم ===")
    matched = match_outcomes(records, trades)
    stats = defaultdict(lambda: {"n": 0, "matched": 0, "pnl": [], "no_trade": 0})
    for rec in records:
        if not rec.get("accepted") or rec.get("type") not in TYPES:
            continue
        bucket = stats[rec["type"]]
        bucket["n"] += 1
        trade = matched.get(id(rec))
        if trade is None:
            bucket["no_trade"] += 1
            continue
        pnl = trade_pnl(trade)
        if pnl is None:
            continue
        bucket["matched"] += 1
        bucket["pnl"].append(pnl)
    for stype in TYPES:
        b = stats.get(stype)
        if not b or not b["n"]:
            continue
        wins = sum(1 for p in b["pnl"] if p > 0.1)
        losses = sum(1 for p in b["pnl"] if p < -0.1)
        avg = sum(b["pnl"]) / len(b["pnl"]) if b["pnl"] else 0.0
        wr = wins / len(b["pnl"]) * 100 if b["pnl"] else 0.0
        print(f"{AR_TYPE[stype]:<10} مقبول {b['n']:>4} | طابق صفقة {b['matched']:>4} | "
              f"بلا صفقة {b['no_trade']:>4} | نجاح {wr:5.1f}% | متوسط {avg:+.2f}% | "
              f"فوز/خسارة {wins}/{losses}")

    if csv_path:
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(["type", "reason", "count", "sole_blocker", "share_pct"])
            for stype in TYPES:
                total = sum(reasons[stype].values())
                for reason, count in reasons[stype].most_common():
                    writer.writerow([stype, reason, count, sole[stype].get(reason, 0),
                                     round(count / total * 100, 2) if total else 0])
        print(f"\n📄 {csv_path}")

    print("\nتذكير: الرفض لا يحمل نتيجة. التقرير يقول أين يُضيّق القمع، لا أي بوابة "
          "خاطئة. الحكم على شرط يحتاج صفقات.")


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="تحليل سجلات الأعلام ومطابقتها بالصفقات المغلقة")
    ap.add_argument("--flags", help="ملف flag_log.json محلي (بدل Gist)")
    ap.add_argument("--trades", help="ملف صفقات مغلقة محلي (بدل Gist)")
    ap.add_argument("--csv", help="ملف CSV لأسباب الرفض")
    ap.add_argument("--since", help="تجاهل الأقدم من هذا التاريخ (YYYY-MM-DD)")
    ap.add_argument("--archive", help="ملف JSONL تراكمي: يضيف الجديد ويحلله كله")
    args = ap.parse_args(argv)

    records = load_flags(args)
    if args.archive:
        added = archive_merge(args.archive, records)
        print(f"🗄️ أُضيف {added} سجلًا جديدًا إلى {args.archive}")
        records = load_archive(args.archive)
    if args.since:
        cutoff = args.since.strip()
        records = [r for r in records if str(r.get("ts", "")) >= cutoff]

    report(records, load_trades(args), args.csv)
    return 0


if __name__ == "__main__":
    sys.exit(main())
