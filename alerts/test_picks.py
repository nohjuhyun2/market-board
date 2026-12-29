"""종목 고르기 규칙 테스트 (네트워크 없음). 실행: python -m unittest alerts/test_picks.py"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import picks  # noqa: E402
import record  # noqa: E402


def rows(closes=None, foreign=100_000, organ=100_000, volume=1_000_000, n=20):
    closes = closes or [50_000] * n
    return [{"date": f"202612{28 - i:02d}", "close": c, "foreign": foreign, "organ": organ, "volume": volume}
            for i, c in enumerate(closes)]


class FlowTest(unittest.TestCase):
    def test_both_buying_passes(self):
        s = picks.flow_signal(rows())
        self.assertEqual((s["foreignDays"], s["organDays"]), (5, 5))
        self.assertAlmostEqual(s["strength"], 20.0)
        self.assertAlmostEqual(s["amount"], 500.0)            # 20만 주 × 5일 × 5만 원 = 500억 원

    def test_one_side_selling_fails(self):
        self.assertIsNone(picks.flow_signal(rows(organ=-10_000)))
        self.assertIsNone(picks.flow_signal(rows(foreign=-10_000)))

    def test_one_big_day_is_not_enough(self):
        r = rows(organ=-1_000)
        r[0]["organ"] = 500_000                               # 합계는 플러스지만 산 날은 하루뿐
        self.assertIsNone(picks.flow_signal(r))

    def test_surge_is_excluded(self):
        self.assertIsNone(picks.flow_signal(rows([53_000] + [50_000] * 19)))                      # 하루 +6%
        self.assertIsNone(picks.flow_signal(rows([56_000, 55_000, 54_000, 53_000, 52_000] + [50_000] * 15)))  # 5일 +12%

    def test_thin_trading_and_weak_buying_fail(self):
        self.assertIsNone(picks.flow_signal(rows(volume=100_000, foreign=10_000, organ=10_000)))  # 하루 50억 원
        self.assertIsNone(picks.flow_signal(rows(foreign=10_000, organ=10_000)))                  # 거래량의 2%

    def test_short_history(self):
        self.assertIsNone(picks.flow_signal(rows()[:5]))


class ValueTest(unittest.TestCase):
    def test_rules(self):
        self.assertAlmostEqual(picks.value_signal(10_000, {"eps": 900, "cnsEps": 1000})["per"], 10)
        self.assertFalse(picks.value_signal(10_000, {"eps": 1000, "cnsEps": None})["forward"])
        self.assertIsNone(picks.value_signal(10_000, {"eps": -5, "cnsEps": 1000}))
        self.assertIsNone(picks.value_signal(10_000, {"eps": 1000, "cnsEps": -5}))
        self.assertIsNone(picks.value_signal(30_000, {"eps": 1000, "cnsEps": 1000}))              # PER 30배

    def test_falling_profit_and_abnormal_per_are_excluded(self):
        self.assertIsNone(picks.value_signal(10_000, {"eps": 1000, "cnsEps": 830}))                # 이익 17% 감소
        self.assertIsNotNone(picks.value_signal(10_000, {"eps": 1000, "cnsEps": 900}))             # 10% 감소까지는 둔다
        self.assertIsNone(picks.value_signal(10_000, {"eps": 4000, "cnsEps": 4100}))               # PER 2.4배
        self.assertIsNone(picks.value_signal(10_000, {"eps": 4000, "cnsEps": None}))               # 지난 이익으로도 2.5배


class CautionTest(unittest.TestCase):
    S = {"day": 0.5, "gap20": 1.0, "close": 10_000}

    def test_drop_and_expensive(self):
        out = picks.cautions(dict(self.S, day=-6.1), {"per": 20}, {"eps": 500, "cnsEps": 500})
        self.assertIn("6.1% 하락", out[0])
        self.assertIn("PER 20배", out[1])

    def test_nothing_found(self):
        self.assertEqual(len(picks.cautions(self.S, {"per": 10}, {"eps": 1000, "cnsEps": 1000})), 1)


class ChooseTest(unittest.TestCase):
    def test_order_industry_and_limit(self):
        r = [{"code": str(i), "industry": "a" if i < 4 else str(i), "strength": 100 - i} for i in range(12)]
        self.assertEqual([x["code"] for x in picks.choose(r)], ["0", "1", "4", "5", "6"])
        self.assertEqual(picks.choose([]), [])


class RecordTest(unittest.TestCase):
    PX = {"d0": 90, "d1": 100, "d2": 101, "d3": 102, "d4": 103, "d5": 104, "d6": 110}

    def test_return_starts_next_day(self):
        self.assertAlmostEqual(record.ret(self.PX, sorted(self.PX), "d0", 5), 10.0)  # d1에 사서 d6에 +10%

    def test_not_yet(self):
        self.assertIsNone(record.ret(self.PX, sorted(self.PX), "d1", 5))
        self.assertIsNone(record.ret(self.PX, sorted(self.PX), "없는 날", 5))

    def test_add_is_idempotent(self):
        h = {"days": []}
        today = {"date": "2026-12-28", "picks": [{"code": "1", "name": "가", "close": 10.0, "reasons": []}]}
        self.assertTrue(record.add(h, today))
        self.assertFalse(record.add(h, today))
        self.assertEqual(h["days"], [{"date": "2026-12-28", "picks": [{"code": "1", "name": "가", "close": 10.0}]}])


if __name__ == "__main__":
    unittest.main()
