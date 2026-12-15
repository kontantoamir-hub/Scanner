"""اختبارات محرك إدارة الصفقات في scanner.py — إعادة بناء من الصفر.

تنبيه الأصالة: هذا الملف ليس الملف الأصلي. الملف الأصلي test_mgmt_engine.py
مفقود من المستودع رغم أن التوثيق يذكره ويدّعي 29 اختبارًا ناجحًا لمحرك إدارة
الصفقات؛ أُعيد بناؤه هنا ضد scanner.py المصحّح نفسه (الدوال والحقول الفعلية
فيه)، وعدد اختباراته الفعلي هو ما يطبعه unittest عند التشغيل، لا 29 بالضرورة.

التغطية: الترتيب الزمني والقاعدة المحافظة داخل الشمعة (الوقف القائم أولًا،
مراحل الإدارة من القمة، الهدف، الوقف الجديد من الشمعة التالية)، شمعة الفتح
بإغلاقها فقط، السقف الزمني، السعر الحالي الطازج عند غياب شموع مراقبة، فجوة
الشموع وجلبها الأمامي، مراحل الإدارة (التعادل/الإغلاق الجزئي/الوقف المتتبع/
قفل الربح)، حمايتا انقلاب السوق وحارس الانعكاس (الفرصة تُستهلك عند فعل فعلي
فقط)، تصنيف أسباب الإغلاق ومنها BE_EXIT وPROFIT_LOCK_EXIT، وعزل الصفقة
التالفة.

التشغيل من جذر المستودع (حيث scanner.py وpaper_trading.py):
    python3 -m unittest test_mgmt_engine -v

محاكاة كاملة: لا شبكة ولا أسرار ولا حالة حقيقية؛ تيليجرام وجلب الشموع
مستبدلة بمحاكاة محلية داخل كل اختبار، واستيراد هذا الملف بلا آثار جانبية
(لا يُعدَّل scanner إلا داخل setUp ويُستعاد بعد كل اختبار). الثوابت مثبّتة
في setUp على قيمها الافتراضية الموثقة حتى لا تتأثر النتائج بمتغيرات بيئة
التشغيل: مخاطرة R=3 (دخول 100، وقف 97)، تعادل عند +1R، TP1=104.5،
هدف العداء 109، مسافة التتبع 1R، عمولة 0.2% (تعادل صافي 100.2)،
سقف زمني 96 ساعة، شمعة مراقبة 5 دقائق.
"""

import contextlib
import io
import time
import unittest
from unittest import mock

import scanner

SYMBOL = "TESTUSDT"
STEP_MS = 5 * 60 * 1000


def _opened_at(hours_ago):
    return time.strftime("%Y-%m-%d %H:%M:%S",
                         time.localtime(time.time() - hours_ago * 3600))


def make_pos(hours_ago=1.0, with_cursor=True, **over):
    """صفقة رسمية سليمة: دخول 100، وقف 97، TP1 عند 104.5، مخاطرة 3.

    المؤشر افتراضيًا عند لحظة الفتح فلا تدخل شمعة الفتح في المعالجة؛
    اختبارات شمعة الفتح تمرّر with_cursor=False.
    """
    pos = {
        "symbol": SYMBOL,
        "type": "official",
        "entry": 100.0,
        "sl": 97.0,
        "tps": [104.5],
        "initial_risk": 3.0,
        "initial_sl": 97.0,
        "opened_at": _opened_at(hours_ago),
        "interval": "1h",
        "alert_message_id": 123,
        "alert_text": "تنبيه اختبار",
        "be_done": False,
        "partial_done": False,
        "trail_activated": False,
        "reversal_acted": False,
        "max_high": 100.0,
        "min_low": 100.0,
    }
    if with_cursor:
        pos["monitor_cursor_ms"] = scanner._parse_opened_epoch_ms(pos["opened_at"])
    pos.update(over)
    return pos


def candle_at(open_ms, high, low, close):
    """شمعة بصيغة المنصة: [الفتح، سعر الفتح، القمة، القاع، الإغلاق، الحجم، الإغلاق زمنيًا]."""
    return [open_ms, str(close), str(high), str(low), str(close), "1",
            open_ms + STEP_MS - 1]


def candle(pos, minutes_after_open, high, low, close):
    opened_ms = scanner._parse_opened_epoch_ms(pos["opened_at"])
    return candle_at(opened_ms + minutes_after_open * 60 * 1000, high, low, close)


class MgmtBase(unittest.TestCase):
    """يثبّت الثوابت على الافتراضيات ويستبدل تيليجرام بجامع رسائل محلي."""

    def setUp(self):
        self.messages = []
        self.strikes = []

        def capture(text, **kwargs):
            self.messages.append(text)
            return True

        def capture_strike(*args, **kwargs):
            self.strikes.append(args)
            return True

        constants = {
            "TM_ENABLED": True,
            "TM_BE_TRIGGER_R": 1.0,
            "TM_PARTIAL_RATIO": 0.5,
            "TM_RUNNER_TP_R": 1.5,
            "TM_TRAIL_R_MULT": 1.0,
            "TRADING_FEE_PCT": 0.2,
            "TIME_STOP_HOURS": 96.0,
            "MONITOR_INTERVAL": "5m",
            "MONITOR_KLINE_LIMIT": 1000,
            "MONITOR_MAX_PAGES": 3,
            "REGIME_PROTECT_ENABLED": True,
            "REGIME_PROTECT_ON": {"trending_down"},
            "REGIME_PROTECT_MIN_PROFIT_PCT": 0.4,
            "REGIME_PROTECT_CLOSE_LOSS_R": 0.5,
            "REVERSAL_CHECK_ENABLED": True,
            "REVERSAL_MIN_HOURS": 2.0,
            "REVERSAL_PROFIT_LOCK_R": 0.5,
            "REVERSAL_EXIT_MAX_LOSS_R": 0.6,
            "INTERVAL": "1h",
        }
        for name, value in constants.items():
            self.enterContext(mock.patch.object(scanner, name, value))
        self.enterContext(mock.patch.object(scanner, "send_telegram", capture))
        self.enterContext(mock.patch.object(scanner, "edit_telegram_strike",
                                            capture_strike))
        self.enterContext(mock.patch.object(scanner, "send_admin_alert", capture))

    def run_check(self, pos, candles=None, price=100.0):
        monitor_map = {pos["symbol"]: candles} if candles is not None else {}
        price_map = {} if price is None else {pos["symbol"]: price}
        return scanner.check_open_positions([pos], price_map, monitor_map)


class ChronologyTests(MgmtBase):
    """الترتيب الزمني والقاعدة المحافظة داخل الشمعة الواحدة."""

    def test_early_stop_not_overwritten_by_later_peak(self):
        """وقف في شمعة مبكرة ثم قمة فوق الهدف لاحقًا: خروج عند الوقف فقط،
        ولا مراحل بأثر رجعي ولا احتساب لقمة الشمعة اللاحقة."""
        pos = make_pos()
        candles = [
            candle(pos, 5, high=101, low=96, close=98),
            candle(pos, 10, high=105, low=104, close=104.8),
        ]
        still, closed = self.run_check(pos, candles)
        self.assertEqual(still, [])
        self.assertEqual(len(closed), 1)
        self.assertEqual(pos["closed_reason"], "SL")
        self.assertEqual(pos["exit_price"], 97.0)
        self.assertFalse(pos["be_done"])
        self.assertFalse(pos["partial_done"])
        self.assertEqual(pos["sl"], 97.0)
        self.assertEqual(pos["max_high"], 100.0)  # قمة ما بعد الخروج لا تُحتسب
        self.assertEqual(len(self.messages), 1)

    def test_unsorted_candles_sorted_before_processing(self):
        pos = make_pos()
        candles = [
            candle(pos, 10, high=105, low=104, close=104.8),
            candle(pos, 5, high=101, low=96, close=98),
        ]
        _, closed = self.run_check(pos, candles)
        self.assertEqual(len(closed), 1)
        self.assertEqual(pos["exit_price"], 97.0)
        self.assertFalse(pos["partial_done"])

    def test_same_candle_standing_stop_wins_over_peak_and_target(self):
        """قمة وقاع الشمعة نفسها: الوقف القائم عند بدايتها أولًا (محافظ)،
        فلا جزئي ولا هدف رغم أن القمة فوق TP1."""
        pos = make_pos()
        _, closed = self.run_check(pos, [candle(pos, 5, high=105, low=96, close=104)])
        self.assertEqual(len(closed), 1)
        self.assertEqual(pos["closed_reason"], "SL")
        self.assertEqual(pos["exit_price"], 97.0)
        self.assertFalse(pos["partial_done"])
        self.assertFalse(pos["be_done"])

    def test_breakeven_stop_applies_from_next_candle_only(self):
        """شمعة فعّلت التعادل (قمة 103.5) وقاعها 100 دون الوقف الجديد 100.2:
        تبقى مفتوحة لأن الوقف الجديد يسري من الشمعة التالية؛ التالية بقاع
        100.1 تغلق BE_EXIT عند 100.2."""
        pos = make_pos()
        still, closed = self.run_check(
            pos, [candle(pos, 5, high=103.5, low=100.0, close=103)])
        self.assertEqual((len(still), closed), (1, []))
        self.assertTrue(pos["be_done"])
        self.assertAlmostEqual(pos["sl"], 100.2)
        _, closed = self.run_check(
            pos, [candle(pos, 10, high=103, low=100.1, close=100.5)])
        self.assertEqual(len(closed), 1)
        self.assertEqual(pos["closed_reason"], "BE_EXIT")
        self.assertAlmostEqual(pos["exit_price"], 100.2)
        self.assertFalse(pos["partial_done"])

    def test_partial_and_trail_stop_not_checked_against_own_candle(self):
        """شمعة الجزئي قاعها 99 دون وقف التتبع الجديد 102: تبقى مفتوحة،
        والشمعة التالية بقاع 101.5 تغلق SL_TRAIL عند 102."""
        pos = make_pos()
        still, closed = self.run_check(
            pos, [candle(pos, 5, high=105, low=99, close=104.8)])
        self.assertEqual((len(still), closed), (1, []))
        self.assertTrue(pos["partial_done"])
        self.assertEqual(pos["partial_exit_price"], 104.5)
        self.assertEqual(pos["tps"], [109.0])
        self.assertEqual(pos["sl"], 102.0)  # قمة 105 ناقص 1R
        _, closed = self.run_check(
            pos, [candle(pos, 10, high=104, low=101.5, close=102)])
        self.assertEqual(len(closed), 1)
        self.assertEqual(pos["closed_reason"], "SL_TRAIL")
        self.assertEqual(pos["exit_price"], 102.0)

    def test_management_before_target_same_candle_runner(self):
        """قمة واحدة فوق هدف العداء: الإدارة أولًا (جزئي عند TP1) ثم الهدف
        القائم بعدها (TP2=109) في الشمعة نفسها، لا إغلاق كامل عند TP1."""
        pos = make_pos()
        _, closed = self.run_check(
            pos, [candle(pos, 5, high=109.5, low=99, close=109.2)])
        self.assertEqual(len(closed), 1)
        self.assertTrue(pos["partial_done"])
        self.assertEqual(pos["closed_reason"], "TP2")
        self.assertEqual(pos["exit_price"], 109.0)
        self.assertTrue(pos["tp_hit"])

    def test_runner_target_on_later_candle(self):
        pos = make_pos()
        candles = [
            candle(pos, 5, high=105, low=99, close=104.8),
            candle(pos, 10, high=109.5, low=103, close=109.2),
        ]
        _, closed = self.run_check(pos, candles)
        self.assertEqual(len(closed), 1)
        self.assertEqual(pos["closed_reason"], "TP2")
        self.assertEqual(pos["exit_price"], 109.0)

    def test_target_without_management_closes_fully_tp1(self):
        with mock.patch.object(scanner, "TM_ENABLED", False):
            pos = make_pos()
            _, closed = self.run_check(
                pos, [candle(pos, 5, high=105, low=99, close=104.8)])
        self.assertEqual(len(closed), 1)
        self.assertEqual(pos["closed_reason"], "TP1")
        self.assertEqual(pos["exit_price"], 104.5)
        self.assertFalse(pos["partial_done"])

    def test_duplicate_candle_time_processed_once_first_wins(self):
        pos = make_pos()
        benign = candle(pos, 5, high=101, low=99, close=100.5)
        evil_duplicate = candle(pos, 5, high=101, low=90, close=95)
        still, closed = self.run_check(pos, [benign, evil_duplicate])
        self.assertEqual((len(still), closed), (1, []))
        self.assertEqual(pos["min_low"], 99.0)

    def test_candle_at_or_before_cursor_ignored(self):
        pos = make_pos()
        old_evil = candle(pos, 0, high=101, low=90, close=95)
        still, closed = self.run_check(
            pos, [old_evil, candle(pos, 5, high=101, low=99, close=100.5)])
        self.assertEqual((len(still), closed), (1, []))
        self.assertEqual(pos["min_low"], 99.0)

    def test_cursor_advances_and_replay_is_noop(self):
        pos = make_pos()
        candles = [
            candle(pos, 5, high=103.5, low=101, close=103),
            candle(pos, 10, high=102, low=101, close=101.5),
        ]
        still, _ = self.run_check(pos, candles, price=101.0)
        self.assertEqual(len(still), 1)
        self.assertEqual(pos["monitor_cursor_ms"], candles[-1][0])
        messages_before = len(self.messages)
        still, closed = self.run_check(pos, candles, price=101.0)  # إعادة نفس الشموع
        self.assertEqual((len(still), closed), (1, []))
        self.assertEqual(len(self.messages), messages_before)

    def test_max_high_min_low_tracked_across_candles(self):
        pos = make_pos()
        self.run_check(pos, [
            candle(pos, 5, high=102, low=98.5, close=101),
            candle(pos, 10, high=101.5, low=99, close=100),
        ])
        self.assertEqual(pos["max_high"], 102.0)
        self.assertEqual(pos["min_low"], 98.5)


class OpeningCandleTests(MgmtBase):
    """شمعة الفتح تُعالج بإغلاقها فقط: قمتها وقاعها قد يسبقان الدخول."""

    def _opening(self, high, low, close):
        pos = make_pos(with_cursor=False)
        opened_ms = scanner._parse_opened_epoch_ms(pos["opened_at"])
        opening_ms = opened_ms - opened_ms % STEP_MS
        return pos, candle_at(opening_ms, high, low, close), opening_ms

    def test_wicks_before_entry_ignored(self):
        pos, opening, opening_ms = self._opening(high=110, low=90, close=101)
        still, closed = self.run_check(pos, [opening], price=101.0)
        self.assertEqual((len(still), closed), (1, []))
        self.assertFalse(pos["partial_done"])
        self.assertFalse(pos["be_done"])
        self.assertEqual(pos["max_high"], 101.0)  # الإغلاق فقط
        self.assertEqual(pos["monitor_cursor_ms"], opening_ms)

    def test_close_below_stop_closes_at_stop(self):
        pos, opening, _ = self._opening(high=101, low=90, close=96)
        _, closed = self.run_check(pos, [opening], price=96.0)
        self.assertEqual(len(closed), 1)
        self.assertEqual(pos["closed_reason"], "SL")
        self.assertEqual(pos["exit_price"], 97.0)  # الوقف لا الإغلاق

    def test_close_above_tp1_starts_runner(self):
        pos, opening, _ = self._opening(high=110, low=90, close=105)
        still, closed = self.run_check(pos, [opening], price=105.0)
        self.assertEqual((len(still), closed), (1, []))
        self.assertTrue(pos["partial_done"])
        self.assertEqual(pos["partial_exit_price"], 104.5)
        self.assertEqual(pos["tps"], [109.0])

    def test_close_at_breakeven_trigger_moves_stop(self):
        pos, opening, _ = self._opening(high=110, low=90, close=103)
        still, closed = self.run_check(pos, [opening], price=103.0)
        self.assertEqual((len(still), closed), (1, []))
        self.assertTrue(pos["be_done"])
        self.assertAlmostEqual(pos["sl"], 100.2)


class ExpiryTests(MgmtBase):
    """السقف الزمني TIME_STOP_HOURS=96."""

    def test_expiry_without_candles_uses_current_price(self):
        pos = make_pos(hours_ago=100)
        _, closed = self.run_check(pos, None, price=101.0)
        self.assertEqual(len(closed), 1)
        self.assertEqual(pos["closed_reason"], "EXPIRED")
        self.assertEqual(pos["exit_price"], 101.0)
        self.assertEqual(pos["monitor_exit_source"], "current_price")

    def test_candle_after_expiry_not_credited(self):
        pos = make_pos(hours_ago=100)
        candles = [
            candle(pos, 95 * 60, high=102, low=100, close=101),
            candle(pos, 97 * 60, high=120, low=119, close=119),
        ]
        _, closed = self.run_check(pos, candles, price=101.0)
        self.assertEqual(len(closed), 1)
        self.assertEqual(pos["closed_reason"], "EXPIRED")
        self.assertEqual(pos["exit_price"], 101.0)  # إغلاق آخر شمعة قبل المهلة
        self.assertFalse(pos["partial_done"])

    def test_candle_exactly_at_expiry_not_credited(self):
        pos = make_pos(hours_ago=100)
        candles = [
            candle(pos, 95 * 60, high=102, low=100, close=101),
            candle(pos, 96 * 60, high=120, low=90, close=119),
        ]
        _, closed = self.run_check(pos, candles, price=101.0)
        self.assertEqual(pos["closed_reason"], "EXPIRED")
        self.assertEqual(pos["exit_price"], 101.0)

    def test_expiry_after_benign_candles_no_post_expiry_candle(self):
        pos = make_pos(hours_ago=100)
        candles = [candle(pos, 95 * 60, high=102, low=100, close=101)]
        _, closed = self.run_check(pos, candles, price=102.0)
        self.assertEqual(len(closed), 1)
        self.assertEqual(pos["closed_reason"], "EXPIRED")
        self.assertEqual(pos["exit_price"], 102.0)

    def test_before_expiry_stays_open(self):
        pos = make_pos(hours_ago=90)
        still, closed = self.run_check(
            pos, [candle(pos, 60, high=101, low=99, close=100.5)], price=100.5)
        self.assertEqual((len(still), closed), (1, []))

    def test_expiry_without_current_price_uses_last_candle_close(self):
        pos = make_pos(hours_ago=100)
        candles = [candle(pos, 95 * 60, high=102, low=100, close=101)]
        _, closed = self.run_check(pos, candles, price=None)
        self.assertEqual(len(closed), 1)
        self.assertEqual(pos["closed_reason"], "EXPIRED")
        self.assertEqual(pos["exit_price"], 101.0)
        self.assertEqual(pos["monitor_exit_source"], "monitor_candle")


class CurrentPriceTests(MgmtBase):
    """غياب شموع مراقبة جديدة: السعر الحالي الطازج وحده يحسم."""

    def test_below_stop_closes_at_actual_price(self):
        pos = make_pos()
        _, closed = self.run_check(pos, None, price=90.0)
        self.assertEqual(len(closed), 1)
        self.assertEqual(pos["closed_reason"], "SL")
        self.assertEqual(pos["exit_price"], 90.0)  # السعر الفعلي لا الوقف
        self.assertEqual(pos["monitor_exit_source"], "current_price")

    def test_at_tp1_starts_runner_not_full_close(self):
        pos = make_pos()
        still, closed = self.run_check(pos, None, price=105.0)
        self.assertEqual((len(still), closed), (1, []))
        self.assertTrue(pos["partial_done"])
        self.assertEqual(pos["partial_exit_price"], 104.5)
        self.assertEqual(pos["tps"], [109.0])
        self.assertEqual(pos["sl"], 102.0)

    def test_beyond_runner_target_closes_tp2(self):
        pos = make_pos()
        _, closed = self.run_check(pos, None, price=110.0)
        self.assertEqual(len(closed), 1)
        self.assertTrue(pos["partial_done"])
        self.assertEqual(pos["closed_reason"], "TP2")
        self.assertEqual(pos["exit_price"], 109.0)

    def test_at_tp1_without_management_closes_tp1(self):
        with mock.patch.object(scanner, "TM_ENABLED", False):
            pos = make_pos()
            _, closed = self.run_check(pos, None, price=105.0)
        self.assertEqual(pos["closed_reason"], "TP1")
        self.assertEqual(pos["exit_price"], 104.5)
        self.assertFalse(pos["partial_done"])

    def test_inside_range_stays_open(self):
        pos = make_pos()
        still, closed = self.run_check(pos, None, price=101.0)
        self.assertEqual((len(still), closed), (1, []))
        self.assertFalse(pos["be_done"])

    def test_invalid_or_missing_price_without_candles_stays_open(self):
        for price in (None, float("nan"), 0, -5, "ليس رقمًا"):
            with self.subTest(price=price):
                pos = make_pos()
                still, closed = self.run_check(pos, None, price=price)
                self.assertEqual((len(still), closed), (1, []))
                self.assertNotIn("closed_reason", pos)

    def test_missing_price_with_benign_candles_stays_open(self):
        pos = make_pos()
        candles = [candle(pos, 5, high=101, low=99, close=100.5)]
        still, closed = self.run_check(pos, candles, price=None)
        self.assertEqual((len(still), closed), (1, []))
        self.assertEqual(pos["monitor_cursor_ms"], candles[0][0])


class ManagementStageTests(MgmtBase):
    """مراحل apply_trade_management مباشرة: تعادل، جزئي، تتبع."""

    def apply(self, pos, high, low=99.0, close=100.0, **kwargs):
        opened_ms = scanner._parse_opened_epoch_ms(pos["opened_at"])
        scanner.apply_trade_management(
            pos, [(opened_ms + STEP_MS, high, low, close)], close, **kwargs)

    def test_breakeven_exactly_at_trigger(self):
        pos = make_pos()
        self.apply(pos, high=103.0)
        self.assertTrue(pos["be_done"])
        self.assertAlmostEqual(pos["sl"], 100.2)  # الدخول + العمولة
        self.assertEqual(pos["sl_before_be"], 97.0)
        self.assertIn("be_triggered_at", pos)
        self.assertEqual(len(self.messages), 1)

    def test_below_breakeven_trigger_no_move(self):
        pos = make_pos()
        self.apply(pos, high=102.99)
        self.assertFalse(pos["be_done"])
        self.assertEqual(pos["sl"], 97.0)
        self.assertEqual(self.messages, [])

    def test_breakeven_once_only(self):
        pos = make_pos()
        self.apply(pos, high=103.5)
        self.apply(pos, high=104.0)
        self.assertEqual(len(self.messages), 1)
        self.assertEqual(pos["sl_before_be"], 97.0)

    def test_partial_exactly_at_tp1_fields(self):
        pos = make_pos()
        self.apply(pos, high=104.5, close=104.5)
        self.assertTrue(pos["partial_done"])
        self.assertEqual(pos["partial_exit_price"], 104.5)
        self.assertEqual(pos["partial_ratio"], 0.5)
        self.assertEqual(pos["initial_tp1"], 104.5)
        self.assertEqual(pos["tps"], [109.0])  # TP1 + 1.5R
        self.assertIn("partial_at", pos)

    def test_gap_jump_activates_all_stages_in_order(self):
        """قفزة فوق TP1 دون تعادل سابق: تعادل ثم جزئي ثم تتبع في حدث واحد."""
        pos = make_pos()
        self.apply(pos, high=106.0, close=106.0)
        self.assertTrue(pos["be_done"])
        self.assertTrue(pos["partial_done"])
        self.assertTrue(pos["trail_activated"])
        self.assertEqual(pos["sl"], 103.0)  # التتبع أعلى من التعادل
        self.assertEqual(len(self.messages), 3)

    def test_trail_only_rises_never_falls(self):
        pos = make_pos()
        self.apply(pos, high=106.0, close=106.0)
        self.assertEqual(pos["sl"], 103.0)
        self.apply(pos, high=104.0, low=103.5, close=104.0)
        self.assertEqual(pos["sl"], 103.0)  # لا هبوط
        self.apply(pos, high=108.0, low=107.0, close=108.0)
        self.assertEqual(pos["sl"], 105.0)
        # رسالة التتبع مرة واحدة عند أول تفعيل فقط
        trail_msgs = [m for m in self.messages if "Trailing Stop مفعّل" in m]
        self.assertEqual(len(trail_msgs), 1)

    def test_no_trail_before_partial(self):
        pos = make_pos()
        self.apply(pos, high=103.9, close=103.9)
        self.assertTrue(pos["be_done"])
        self.assertFalse(pos["trail_activated"])
        self.assertAlmostEqual(pos["sl"], 100.2)  # لا 100.9

    def test_management_disabled_noop(self):
        with mock.patch.object(scanner, "TM_ENABLED", False):
            pos = make_pos()
            self.apply(pos, high=110.0, close=110.0)
        self.assertFalse(pos["be_done"])
        self.assertFalse(pos["partial_done"])
        self.assertEqual(pos["sl"], 97.0)
        self.assertEqual(self.messages, [])

    def test_legacy_position_without_initial_risk(self):
        pos = make_pos()
        del pos["initial_risk"]
        self.apply(pos, high=103.0)  # R مستنتجة من الدخول والوقف
        self.assertTrue(pos["be_done"])

    def test_nonpositive_risk_noop(self):
        pos = make_pos(sl=101.0)
        del pos["initial_risk"]
        self.apply(pos, high=110.0, close=110.0)
        self.assertFalse(pos["be_done"])
        self.assertFalse(pos["partial_done"])
        self.assertEqual(pos["sl"], 101.0)

    def test_silent_and_no_notify_suppress_messages_not_stages(self):
        pos = make_pos()
        self.apply(pos, high=106.0, close=106.0, notify=False)
        self.assertTrue(pos["partial_done"])
        self.assertEqual(self.messages, [])
        pos2 = make_pos()
        self.apply(pos2, high=106.0, close=106.0, silent=True)
        self.assertTrue(pos2["partial_done"])
        self.assertEqual(self.messages, [])

    def test_initial_tp1_preserved_after_partial(self):
        pos = make_pos()
        self.apply(pos, high=105.0, close=105.0)
        self.apply(pos, high=108.0, low=107.0, close=108.0)
        self.assertEqual(pos["initial_tp1"], 104.5)
        self.assertEqual(pos["partial_exit_price"], 104.5)
        self.assertEqual(pos["tps"], [109.0])

    def test_silent_early_position_close_sends_no_telegram(self):
        pos = make_pos(type="early", alert_message_id=None)
        _, closed = self.run_check(pos, None, price=90.0)
        self.assertEqual(len(closed), 1)
        self.assertEqual(self.messages, [])


class CloseClassificationTests(MgmtBase):
    """تصنيف أسباب الإغلاق ورسائله."""

    def close_with_candle(self, pos, high, low, close):
        return self.run_check(pos, [candle(pos, 10, high, low, close)], price=close)

    def test_plain_stop_is_sl(self):
        pos = make_pos()
        self.close_with_candle(pos, 101, 96, 98)
        self.assertEqual(pos["closed_reason"], "SL")
        self.assertIn("وقف الخسارة", self.messages[0])

    def test_breakeven_exit_is_be_exit(self):
        pos = make_pos(sl=100.2, be_done=True, sl_before_be=97.0)
        self.close_with_candle(pos, 101, 100.1, 100.15)
        self.assertEqual(pos["closed_reason"], "BE_EXIT")
        self.assertAlmostEqual(pos["exit_price"], 100.2)
        self.assertIn("التعادل", self.messages[0])

    def test_profit_lock_exit_classified_positive(self):
        pos = make_pos(sl=102.0, be_done=True, sl_before_reversal_lock=97.0)
        self.close_with_candle(pos, 103, 101.9, 102.0)
        self.assertEqual(pos["closed_reason"], "PROFIT_LOCK_EXIT")
        self.assertEqual(pos["exit_price"], 102.0)
        self.assertIn("+2.00%", self.messages[0])

    def test_trail_exit_takes_precedence_over_profit_lock(self):
        pos = make_pos(sl=102.0, be_done=True, partial_done=True,
                       partial_exit_price=104.5, partial_ratio=0.5,
                       sl_before_reversal_lock=97.0, tps=[109.0])
        self.close_with_candle(pos, 103, 101.9, 102.0)
        self.assertEqual(pos["closed_reason"], "SL_TRAIL")

    def test_tp_labels_in_messages(self):
        pos = make_pos()
        with mock.patch.object(scanner, "TM_ENABLED", False):
            self.close_with_candle(pos, 105, 99, 104.8)
        self.assertIn("TP1: 104.5", self.messages[0])
        self.messages.clear()
        pos2 = make_pos(tps=[109.0], partial_done=True, partial_exit_price=104.5,
                        partial_ratio=0.5, be_done=True, sl=100.2)
        self.close_with_candle(pos2, 109.5, 108, 109.2)
        self.assertEqual(pos2["closed_reason"], "TP2")
        joined = "\n".join(self.messages)
        self.assertIn("TP2: 109", joined)
        self.assertNotIn("TP1: 109", joined)

    def test_already_closed_position_relayed_without_reevaluation(self):
        pos = make_pos(closed_reason="SL", exit_price=97.0,
                       closed_at=_opened_at(0.5))
        still, closed = self.run_check(pos, None, price=50.0)
        self.assertEqual((still, len(closed)), ([], 1))
        self.assertEqual(pos["exit_price"], 97.0)
        self.assertEqual(self.messages, [])


class _Resp:
    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


class MonitorFetchTests(MgmtBase):
    """جلب شموع المراقبة: أمامي من المؤشر، والفجوة توقف التقدم."""

    START = 1_700_000_000_000  # مضاعف لخطوة 5 دقائق

    def fetch(self, batch, start=None, end=None, now_offset_steps=100):
        start = self.START if start is None else start
        end = start + 10 * STEP_MS if end is None else end
        now_s = (start + now_offset_steps * STEP_MS) / 1000
        with mock.patch.object(scanner, "_request_with_retry",
                               return_value=_Resp(batch)), \
                mock.patch("time.time", return_value=now_s):
            return scanner.fetch_monitor_candles(SYMBOL, start, end)

    def test_internal_gap_stops_advance_with_warning(self):
        batch = [candle_at(self.START, 101, 99, 100),
                 candle_at(self.START + STEP_MS, 101, 99, 100),
                 candle_at(self.START + 4 * STEP_MS, 101, 99, 100)]
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            out = self.fetch(batch)
        self.assertEqual([int(k[0]) for k in out],
                         [self.START, self.START + STEP_MS])
        self.assertIn("فجوة", buf.getvalue())

    def test_leading_gap_returns_nothing(self):
        batch = [candle_at(self.START + 3 * STEP_MS, 101, 99, 100)]
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            out = self.fetch(batch)
        self.assertEqual(out, [])
        self.assertIn("فجوة", buf.getvalue())

    def test_gap_truncation_keeps_cursor_before_gap(self):
        """تكامل: ما بعد الفجوة لا يُحتسب ولا يتقدم المؤشر فوقه."""
        pos = make_pos()
        opened_ms = pos["monitor_cursor_ms"]
        batch = [candle_at(opened_ms + STEP_MS, 101, 99, 100.5),
                 candle_at(opened_ms + 5 * STEP_MS, 120, 90, 119)]
        with contextlib.redirect_stdout(io.StringIO()):
            candles = self.fetch(batch, start=opened_ms + 1,
                                 end=opened_ms + 10 * STEP_MS)
        still, closed = self.run_check(pos, candles, price=100.5)
        self.assertEqual((len(still), closed), (1, []))
        self.assertEqual(pos["monitor_cursor_ms"], opened_ms + STEP_MS)
        self.assertFalse(pos["partial_done"])

    def test_forward_pagination_covers_from_start_and_dedupes(self):
        pages = [
            [candle_at(self.START + i * STEP_MS, 101, 99, 100) for i in range(3)],
            # صفحة ثانية متداخلة بشمعة مكررة ثم جديدتين
            [candle_at(self.START + i * STEP_MS, 101, 99, 100) for i in (2, 3, 4)],
        ]
        calls = []

        def fake_request(url, params=None, **kwargs):
            calls.append(dict(params))
            return _Resp(pages[len(calls) - 1] if len(calls) <= len(pages) else [])

        with mock.patch.object(scanner, "_request_with_retry",
                               side_effect=fake_request), \
                mock.patch.object(scanner, "MONITOR_KLINE_LIMIT", 3), \
                mock.patch.object(scanner, "MONITOR_MAX_PAGES", 5), \
                mock.patch("time.time",
                           return_value=(self.START + 100 * STEP_MS) / 1000):
            out = scanner.fetch_monitor_candles(
                SYMBOL, self.START, self.START + 5 * STEP_MS)
        self.assertEqual([int(k[0]) for k in out],
                         [self.START + i * STEP_MS for i in range(5)])
        self.assertEqual(calls[0]["startTime"], self.START)
        self.assertEqual(calls[1]["startTime"], self.START + 3 * STEP_MS)

    def test_unclosed_candle_excluded(self):
        batch = [candle_at(self.START, 101, 99, 100),
                 candle_at(self.START + STEP_MS, 101, 99, 100)]
        # الآن داخل الشمعة الثانية: لم تُغلق بعد
        out = self.fetch(batch, now_offset_steps=1.5)
        self.assertEqual([int(k[0]) for k in out], [self.START])

    def test_monitor_map_one_fetch_per_symbol_earliest_start(self):
        pos_cursor = make_pos()
        pos_fresh = make_pos(with_cursor=False, hours_ago=2)
        calls = []

        def fake_fetch(symbol, start_ms, end_ms=None):
            calls.append((symbol, start_ms))
            return []

        with mock.patch.object(scanner, "fetch_monitor_candles",
                               side_effect=fake_fetch):
            result = scanner._monitor_candle_map([pos_cursor, pos_fresh])
        self.assertEqual(list(result), [SYMBOL])
        self.assertEqual(len(calls), 1)
        opened_fresh = scanner._parse_opened_epoch_ms(pos_fresh["opened_at"])
        opening_ms = opened_fresh - opened_fresh % STEP_MS
        # البداية الأبكر: شمعة فتح الصفقة بلا مؤشر، لا مؤشر الأخرى +1
        self.assertEqual(calls[0][1], opening_ms)

    def test_monitor_map_fetch_failure_is_empty_not_crash(self):
        pos = make_pos()
        with mock.patch.object(scanner, "fetch_monitor_candles",
                               side_effect=RuntimeError("شبكة")), \
                contextlib.redirect_stdout(io.StringIO()):
            result = scanner._monitor_candle_map([pos])
        self.assertEqual(result, {SYMBOL: []})


class RegimeProtectTests(MgmtBase):
    """حماية انقلاب السوق: تعادل للرابحة، خروج للخاسرة حاليًا، مرة واحدة."""

    def protect(self, pos, price, regime="trending_down"):
        return scanner.protect_positions_on_regime_flip(
            [pos], regime, {SYMBOL: price})

    def test_profitable_moves_to_breakeven_once(self):
        pos = make_pos(hours_ago=10)
        still, closed = self.protect(pos, 101.0)  # +1% فوق حد 0.4%
        self.assertEqual((len(still), closed), (1, []))
        self.assertAlmostEqual(pos["sl"], 100.2)
        self.assertEqual(pos["sl_before_regime_protect"], 97.0)
        self.assertTrue(pos["regime_protected"])
        self.assertTrue(pos["be_done"])
        self.assertEqual(pos["regime_protected_regime"], "trending_down")
        self.assertEqual(len(self.messages), 1)
        # مرة واحدة: هبوط لاحق لا يغلقها هنا
        still, closed = self.protect(pos, 98.0)
        self.assertEqual((len(still), closed), (1, []))

    def test_profitable_but_stop_already_above_breakeven_no_action(self):
        """لا فعل فعلي فلا تُستهلك الحماية ولا رسالة."""
        pos = make_pos(hours_ago=10, sl=100.5)
        still, closed = self.protect(pos, 101.0)
        self.assertEqual((len(still), closed), (1, []))
        self.assertEqual(pos["sl"], 100.5)
        self.assertNotIn("regime_protected", pos)
        self.assertEqual(self.messages, [])

    def test_current_loss_at_half_r_closes_regime_exit(self):
        pos = make_pos(hours_ago=10)
        still, closed = self.protect(pos, 98.5)  # خسارة 0.5R بالضبط
        self.assertEqual((still, len(closed)), ([], 1))
        self.assertEqual(pos["closed_reason"], "REGIME_EXIT")
        self.assertEqual(pos["exit_price"], 98.5)
        self.assertEqual(len(self.messages), 1)

    def test_recovered_historical_low_not_closed(self):
        pos = make_pos(hours_ago=10, min_low=98.0)
        still, closed = self.protect(pos, 100.2)  # تعافت؛ ربح دون الحد
        self.assertEqual((len(still), closed), (1, []))
        self.assertEqual(pos["sl"], 97.0)

    def test_small_loss_and_small_profit_no_action(self):
        pos = make_pos(hours_ago=10)
        still, closed = self.protect(pos, 99.0)  # خسارة 1/3R دون 0.5R
        self.assertEqual((len(still), closed), (1, []))
        pos2 = make_pos(hours_ago=10)
        still, closed = self.protect(pos2, 100.3)  # ربح 0.3% دون 0.4%
        self.assertEqual((len(still), closed), (1, []))
        self.assertEqual(pos2["sl"], 97.0)
        self.assertEqual(self.messages, [])

    def test_loss_below_stop_left_for_candle_check(self):
        pos = make_pos(hours_ago=10)
        still, closed = self.protect(pos, 96.0)  # دون الوقف أصلًا
        self.assertEqual((len(still), closed), (1, []))
        self.assertNotIn("closed_reason", pos)

    def test_be_done_or_already_protected_skipped(self):
        for over in ({"be_done": True}, {"regime_protected": True}):
            with self.subTest(over=over):
                pos = make_pos(hours_ago=10, **over)
                still, closed = self.protect(pos, 98.0)
                self.assertEqual((len(still), closed), (1, []))

    def test_inactive_regimes_and_disabled_untouched(self):
        for regime in (None, "ranging", "trending_up"):
            with self.subTest(regime=regime):
                pos = make_pos(hours_ago=10)
                still, closed = self.protect(pos, 98.0, regime=regime)
                self.assertEqual((len(still), closed), (1, []))
                self.assertEqual(pos["sl"], 97.0)
        with mock.patch.object(scanner, "REGIME_PROTECT_ENABLED", False):
            pos = make_pos(hours_ago=10)
            still, closed = self.protect(pos, 98.0)
            self.assertEqual((len(still), closed), (1, []))


class ReversalGuardTests(MgmtBase):
    """حارس الانعكاس المحلي: الفرصة تُستهلك عند فعل فعلي فقط."""

    def guard(self, pos, price, detected=True):
        with mock.patch.object(scanner, "coin_reversal_detected",
                               return_value=(detected, "انعكاس مؤكد")) as detector:
            result = scanner.reversal_guard([pos], {SYMBOL: price})
        return result, detector

    def test_profit_lock_raises_stop_to_half_peak(self):
        pos = make_pos(hours_ago=10, max_high=106.0)  # قمة +2R
        (still, closed, acted), _ = self.guard(pos, 104.0)
        self.assertEqual((len(still), closed, acted), (1, [], 1))
        self.assertEqual(pos["sl"], 103.0)  # منتصف الربح الأعلى
        self.assertEqual(pos["sl_before_reversal_lock"], 97.0)
        self.assertTrue(pos["reversal_acted"])
        self.assertEqual(pos["reversal_reason"], "انعكاس مؤكد")
        self.assertEqual(len(self.messages), 1)

    def test_profit_lock_above_market_closes_at_current(self):
        pos = make_pos(hours_ago=10, max_high=106.0)
        (still, closed, acted), _ = self.guard(pos, 101.0)  # القفل 103 فوق السوق
        self.assertEqual((still, len(closed), acted), ([], 1, 1))
        self.assertEqual(pos["closed_reason"], "REVERSAL_EXIT")
        self.assertEqual(pos["exit_price"], 101.0)  # السعر الفعلي لا الوهمي

    def test_existing_stop_above_lock_keeps_opportunity(self):
        pos = make_pos(hours_ago=10, max_high=104.0, sl=102.5)
        (still, closed, acted), _ = self.guard(pos, 103.5)  # القفل 102 دون الوقف
        self.assertEqual((len(still), closed, acted), (1, [], 0))
        self.assertFalse(pos["reversal_acted"])
        self.assertEqual(pos["sl"], 102.5)
        self.assertEqual(self.messages, [])

    def test_small_current_loss_exits_early(self):
        pos = make_pos(hours_ago=10, max_high=100.5)
        (still, closed, acted), _ = self.guard(pos, 99.0)  # خسارة 1/3R < 0.6R
        self.assertEqual((still, len(closed), acted), ([], 1, 1))
        self.assertEqual(pos["closed_reason"], "REVERSAL_EXIT")
        self.assertEqual(pos["exit_price"], 99.0)

    def test_between_branch_moves_to_breakeven(self):
        pos = make_pos(hours_ago=10, max_high=101.0)  # قمة +1/3R دون حد القفل
        (still, closed, acted), _ = self.guard(pos, 100.8)
        self.assertEqual((len(still), closed, acted), (1, [], 1))
        self.assertTrue(pos["be_done"])
        self.assertAlmostEqual(pos["sl"], 100.2)
        self.assertTrue(pos["reversal_acted"])

    def test_no_possible_action_keeps_opportunity(self):
        """خسارة عميقة قرب الوقف والتعادل منفذ: لا فعل، فلا استهلاك."""
        pos = make_pos(hours_ago=10, max_high=100.5, be_done=True)
        (still, closed, acted), _ = self.guard(pos, 97.2)
        self.assertEqual((len(still), closed, acted), (1, [], 0))
        self.assertFalse(pos["reversal_acted"])

    def test_not_detected_keeps_opportunity_for_later(self):
        pos = make_pos(hours_ago=10, max_high=106.0)
        (still, closed, acted), _ = self.guard(pos, 104.0, detected=False)
        self.assertEqual((len(still), closed, acted), (1, [], 0))
        self.assertFalse(pos["reversal_acted"])
        (still, closed, acted), _ = self.guard(pos, 104.0, detected=True)
        self.assertEqual(acted, 1)
        self.assertEqual(pos["sl"], 103.0)

    def test_too_young_not_checked(self):
        pos = make_pos(hours_ago=1)  # دون REVERSAL_MIN_HOURS=2
        (still, closed, acted), detector = self.guard(pos, 99.0)
        self.assertEqual((len(still), closed, acted), (1, [], 0))
        detector.assert_not_called()

    def test_already_acted_or_closed_skipped(self):
        for over in ({"reversal_acted": True}, {"closed_reason": "SL"}):
            with self.subTest(over=over):
                pos = make_pos(hours_ago=10, **over)
                (still, closed, acted), detector = self.guard(pos, 99.0)
                self.assertEqual((len(still), closed, acted), (1, [], 0))
                detector.assert_not_called()

    def test_disabled_guard_noop(self):
        with mock.patch.object(scanner, "REVERSAL_CHECK_ENABLED", False):
            pos = make_pos(hours_ago=10)
            (still, closed, acted), detector = self.guard(pos, 99.0)
        self.assertEqual((len(still), closed, acted), (1, [], 0))
        detector.assert_not_called()

    def test_recovered_position_not_exited_as_loser(self):
        pos = make_pos(hours_ago=10, min_low=98.0, max_high=101.0)
        (still, closed, acted), _ = self.guard(pos, 100.8)
        self.assertEqual(closed, [])
        self.assertEqual(len(still), 1)


class CoinReversalDetectionTests(MgmtBase):
    """كشف الانعكاس نفسه بمحاكاة جلب الشموع، وفشله الآمن."""

    def klines(self, closes):
        now_ms = int(time.time() * 1000)
        return [[now_ms - (len(closes) - i) * 3600000, "0", "0", "0", str(c),
                 "1", now_ms - (len(closes) - i) * 3600000 + 3599999]
                for i, c in enumerate(closes)]

    def test_detects_confirmed_reversal(self):
        closes = [100 + i * 0.1 for i in range(40)] + [100.0, 99.0, 98.0]
        with mock.patch.object(scanner, "fetch_klines",
                               return_value=self.klines(closes)):
            detected, why = scanner.coin_reversal_detected(SYMBOL, "1h")
        self.assertTrue(detected)
        self.assertIn("EMA", why)

    def test_uptrend_not_detected(self):
        closes = [100 + i * 0.1 for i in range(43)]
        with mock.patch.object(scanner, "fetch_klines",
                               return_value=self.klines(closes)):
            detected, _ = scanner.coin_reversal_detected(SYMBOL, "1h")
        self.assertFalse(detected)

    def test_insufficient_data_and_fetch_failure_fail_safe(self):
        with mock.patch.object(scanner, "fetch_klines",
                               return_value=self.klines([100.0] * 10)):
            self.assertEqual(scanner.coin_reversal_detected(SYMBOL, "1h"),
                             (False, ""))
        with mock.patch.object(scanner, "fetch_klines",
                               side_effect=RuntimeError("شبكة")), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(scanner.coin_reversal_detected(SYMBOL, "1h"),
                             (False, ""))


class CorruptPositionTests(MgmtBase):
    """عزل الصفقة التالفة دون إيقاف تتبع البقية أو حذفها أو إغلاقها خطأً."""

    def test_corrupt_isolated_others_processed(self):
        bad = make_pos(symbol="BADUSDT", entry=0)
        good = make_pos()
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            still, closed = scanner.check_open_positions(
                [bad, good], {"BADUSDT": 10.0, SYMBOL: 96.0}, {})
        self.assertEqual([p["symbol"] for p in still], ["BADUSDT"])
        self.assertEqual([p["symbol"] for p in closed], [SYMBOL])
        self.assertNotIn("closed_reason", bad)
        self.assertIn("تالفة", buf.getvalue())

    def test_invalid_reasons_and_valid_trailing_stop(self):
        self.assertIsNone(scanner._position_invalid_reason(make_pos()))
        # وقف فوق الدخول شرعي بعد التعادل/التتبع
        self.assertIsNone(scanner._position_invalid_reason(make_pos(sl=103.0)))
        for over in ({"entry": float("nan")}, {"entry": 0}, {"sl": -1},
                     {"sl": float("inf")}, {"tps": ["x"]}, {"tps": [0]},
                     {"tps": "104.5"}, {"symbol": ""}, {"symbol": None},
                     {"entry": "ليس رقمًا"}, {"entry": "100"}, {"sl": "97"},
                     {"tps": ["104.5"]}, {"opened_at": None},
                     {"opened_at": "ليس وقتًا"}):
            with self.subTest(over=over):
                self.assertIsNotNone(
                    scanner._position_invalid_reason(make_pos(**over)))
        self.assertIsNotNone(scanner._position_invalid_reason("ليست قاموسًا"))

    def test_non_dict_position_isolated(self):
        """عنصر غير قاموس يُعزل خامًا كما هو ولا يوقف تتبع البقية."""
        good = make_pos()
        with contextlib.redirect_stdout(io.StringIO()):
            still, closed = scanner.check_open_positions(
                ["عنصر تالف", good], {SYMBOL: 96.0}, {})
        self.assertEqual([p["symbol"] for p in closed], [SYMBOL])
        self.assertEqual(still, ["عنصر تالف"])

    def test_missing_opened_at_isolated(self):
        """صفقة بلا opened_at تالفة تُعزل خامًا، لا تنهار عند السقف الزمني."""
        pos = make_pos()
        del pos["opened_at"]
        raw = dict(pos)
        with contextlib.redirect_stdout(io.StringIO()):
            still, closed = scanner.check_open_positions(
                [pos], {SYMBOL: 101.0}, {})
        self.assertEqual((len(still), closed), (1, []))
        self.assertEqual(still[0], raw)

    def test_string_entry_isolated(self):
        """entry نصي رقمي تلف يُعزل خامًا بلا تحويل صامت ولا انهيار إغلاق."""
        pos = make_pos(entry="100")
        with contextlib.redirect_stdout(io.StringIO()):
            still, closed = scanner.check_open_positions(
                [pos], {SYMBOL: 96.0}, {})
        self.assertEqual((len(still), closed), (1, []))
        self.assertEqual(still[0]["entry"], "100")
        self.assertNotIn("closed_reason", still[0])


if __name__ == "__main__":
    unittest.main()
