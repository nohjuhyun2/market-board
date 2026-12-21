"""'오늘 크게 움직인 종목' 고르기·기사 고르기 테스트 (네트워크 없이 돈다).

  python -m unittest alerts/test_movers.py
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
import movers  # noqa: E402

DAY = "2026-12-21"


def row(name, chg, cap=5e12, value=5e10, market="KOSPI", kind="stock", date=DAY, code=None, halted=False):
    return {"code": code or name, "symbol": code or name, "name": name, "market": market, "kind": kind,
            "halted": halted, "price": 1000.0, "chg": chg, "cap": cap, "value": value, "date": date,
            "industry": None, "currency": "KRW" if market in ("KOSPI", "KOSDAQ") else "USD"}


class Junk(unittest.TestCase):
    rule = movers.RULES["kr"]

    def junk(self, r):
        return movers.is_junk(r, self.rule, DAY)

    def test_normal_stock_passes(self):
        self.assertIsNone(self.junk(row("현대차", 16.3)))

    def test_excludes(self):
        self.assertEqual(self.junk(row("현대차2우B", 8.6)), "우선주")
        self.assertEqual(self.junk(row("일양약품우", 30)), "우선주")
        self.assertEqual(self.junk(row("KODEX 200", 3, kind="etf")), "ETF 등")
        self.assertEqual(self.junk(row("하나30호스팩", 30)), "스팩")
        self.assertEqual(self.junk(row("작은회사", 30, cap=3e11)), "시총 미달")
        self.assertEqual(self.junk(row("한산한회사", 30, value=1e9)), "거래대금 미달")
        self.assertEqual(self.junk(row("정지", 0, halted=True)), "거래정지")
        self.assertEqual(self.junk(row("어제", 9, date="2026-12-18")), "오늘 거래 없음")

    def test_us_name_with_u_is_not_preferred(self):
        r = row("메이우", 5, cap=2e10, value=2e8, market="NYSE")
        self.assertIsNone(movers.is_junk(r, movers.RULES["us"], DAY))


class Pick(unittest.TestCase):
    def test_threshold_and_order(self):
        rows = [row("A", 6), row("B", 12), row("C", -7), row("D", 3.9), row("E", -5), row("F", -20, cap=1e11)]
        picks, met = movers.pick(rows, "kr", DAY)
        self.assertTrue(met)
        self.assertEqual([r["name"] for r in picks], ["B", "A", "C", "E"])

    def test_per_side_limit(self):
        rows = [row(f"U{i}", 6 + i) for i in range(8)]
        picks, _ = movers.pick(rows, "kr", DAY)
        self.assertEqual(len(picks), movers.PER_SIDE)

    def test_fallback_when_quiet(self):
        rows = [row("A", 1), row("B", -3), row("C", 2), row("D", 0.5)]
        picks, met = movers.pick(rows, "kr", DAY)
        self.assertFalse(met)
        self.assertEqual([r["name"] for r in picks], ["C", "A", "B"])

    def test_duplicate_code_once(self):
        picks, _ = movers.pick([row("A", 9, code="1"), row("A", 9, code="1")], "kr", DAY)
        self.assertEqual(len(picks), 1)


class Headline(unittest.TestCase):
    def best(self, titles, names, up, tagged=False):
        h = movers.best_headline([{"title": t, "source": "x", "tagged": tagged} for t in titles], names, up)
        return h and h["title"]

    def test_prefers_reason_over_price_report(self):
        titles = ["[마감분석] 현대차 16.33% 상승 마감, 31만 7000원 기록",
                  "로봇 기대에 현대차 주가 15% 급등"]
        self.assertEqual(self.best(titles, ["현대차"], True), titles[1])

    def test_price_report_alone_is_not_a_reason(self):
        self.assertIsNone(self.best(["현대오토에버 주가 57,000원 상승 후 장마감"], ["현대오토에버"], True))

    def test_other_company_with_same_suffix(self):
        self.assertIsNone(self.best(["하나마이크론, 패키징 수주로 주가 급등"], ["마이크론"], False))

    def test_tagged_group_article_without_name(self):
        t = "로봇 사업 기대감에 현대차그룹주 일제히 강세"
        self.assertEqual(self.best([t], ["현대오토에버"], True, tagged=True), t)
        self.assertIsNone(self.best(["코스피 5300선 턱밑 마감"], ["현대오토에버"], True, tagged=True))

    def test_option_quote_pages_skipped(self):
        self.assertIsNone(self.best(["RBRK Jan 2027 114.000 call (RBRK270108C00114000) Interactive Stock Chart"],
                                    ["RBRK"], True))

    def test_english_reason(self):
        t = "Sandisk (SNDK) Stock Falls As Weak NAND Outlook Hits Chip Sector"
        self.assertEqual(self.best([t], ["SNDK", "Sandisk"], False), t)


class Text(unittest.TestCase):
    def test_short_name(self):
        self.assertEqual(movers.short_name("크레도 테크놀로지 그룹 홀딩"), "크레도")
        self.assertEqual(movers.short_name("마이크론 테크놀로지"), "마이크론")

    def test_cap_text(self):
        self.assertEqual(movers.cap_text({"currency": "USD", "cap": 1.7e10}), "170억 달러")
        self.assertEqual(movers.cap_text({"currency": "USD", "cap": 2.1e12}), "2.1조 달러")
        self.assertEqual(movers.cap_text({"currency": "KRW", "cap": 6.4e13}), "64조")
        self.assertEqual(movers.cap_text({"currency": "KRW", "cap": 1.1e12}), "1.1조")

    def test_numbers_hint(self):
        self.assertTrue(movers.numbers_hint(3.0, 2.5, "코스피", None).startswith("시장 전체"))
        self.assertTrue(movers.numbers_hint(8.0, 1.0, "코스피", 7.5).startswith("업종 공통"))
        self.assertTrue(movers.numbers_hint(16.3, 2.7, "코스피", 2.3).startswith("종목 고유"))


if __name__ == "__main__":
    unittest.main()
