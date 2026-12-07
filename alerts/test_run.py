"""1시간 알림 판단 규칙 테스트 (네트워크 없이 돈다).

  python -m unittest alerts/test_run.py
"""
import sys
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
import run  # noqa: E402

KST = ZoneInfo("Asia/Seoul")


def ts(h, m):
    return int(datetime(2026, 12, 8, h, m, tzinfo=KST).timestamp())


def candles(h, price_of_minute):
    return [{"t": ts(h, m), "c": price_of_minute(m)} for m in range(60)]


class DayMoveDedupe(unittest.TestCase):
    """하루 급변은 직전 시간대 내내 기준을 넘어 있었을 때만 '이미 알림'으로 본다."""

    def test_held_whole_previous_hour(self):
        pts = candles(10, lambda m: 107.5) + candles(11, lambda m: 108)[:20]
        self.assertTrue(run.day_move_already_alerted("X", {"X": pts}, 108, 8.0, 6.0, ts(11, 20)))

    def test_crossed_during_previous_hour_alerts_again(self):
        # 10:30에 기준을 넘었다면 10시대 실행이 10:30 전에 돌았을 수도 있다 → 다시 알린다
        pts = candles(10, lambda m: 104 if m < 30 else 107) + candles(11, lambda m: 108)[:20]
        self.assertFalse(run.day_move_already_alerted("X", {"X": pts}, 108, 8.0, 6.0, ts(11, 20)))

    def test_first_hour_of_session_always_alerts(self):
        pts = candles(9, lambda m: 107)[:40]
        self.assertFalse(run.day_move_already_alerted("X", {"X": pts}, 107, 7.0, 6.0, ts(9, 40)))

    def test_falling_stock(self):
        pts = candles(13, lambda m: 92.5)
        self.assertTrue(run.day_move_already_alerted("X", {"X": pts}, 92, -8.0, 6.0, ts(14, 10)))

    def test_no_minutes_means_alert(self):
        self.assertFalse(run.day_move_already_alerted("X", {}, 108, 8.0, 6.0, ts(11, 20)))


class FailureLine(unittest.TestCase):
    def test_report_mentions_failed_codes(self):
        cfg = {"zones": [{"id": "mid", "label": "사이", "short": "사이", "signal": "중립", "action": "-"}] * 5}
        j = {"code": "005930", "name": "삼성전자", "currency": "KRW", "price": 1.0, "chgDay": 0.1, "chg1h": None,
             "refLabel": None, "band": {"lo": [1, 1], "hi": [2, 2]}, "rank": 2, "zone": cfg["zones"][0],
             "edge": {}, "urgent": [], "watch": [], "action": "-", "open": False, "factor": None, "held": False}
        msgs = run.build_messages([j], datetime(2026, 12, 8, 10, 5, tzinfo=KST), cfg, {}, ["000660", "NVDA.O"])
        self.assertIn("시세를 받지 못한 종목 2개", msgs[-1].text)


if __name__ == "__main__":
    unittest.main()
