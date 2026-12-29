"""오늘의 포인트 문장 테스트 (네트워크 없음). 실행: python -m unittest alerts/test_today.py"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
import today  # noqa: E402


def mk(chg=-2.05, foreign=5294, organ=17000, individual=-22000, up=244, down=620, flat=45):
    return {"name": "코스피", "chg": chg, "foreign": foreign, "organ": organ, "individual": individual,
            "up": up, "down": down, "flat": flat}


def tr(last=5139, prev=5246, ma20=5222):
    return {"KOSPI": {"last": last, "prev": prev, "ma20": ma20, "gap20": (last / ma20 - 1) * 100}}


class HeadlineTest(unittest.TestCase):
    def test_closed_and_open(self):
        self.assertEqual(today.headline(mk(), False), "코스피가 2.05% 내렸어요. 외국인·기관이 사고 개인이 팔았어요.")
        self.assertEqual(today.headline(mk(chg=1.08), True), "코스피가 1.08% 오르는 중이에요. 외국인·기관이 사고 개인이 팔고 있어요.")

    def test_flat_and_missing(self):
        self.assertEqual(today.headline(mk(chg=0.02, foreign=None), False), "코스피는 거의 그대로 끝났어요.")


class PointsTest(unittest.TestCase):
    def test_falling_but_big_hands_buy(self):
        p = today.points(mk(), None, tr())
        self.assertEqual([x["title"] for x in p], ["내리는데 외국인·기관은 샀어요", "오른 종목이 27%뿐이에요",
                                                  "코스피가 20일 평균 아래로 내려왔어요"])
        self.assertIn("2.2조 원", p[0]["check"])

    def test_quiet_day_has_no_points(self):
        self.assertEqual(today.points(mk(chg=0.1, up=450, down=420), None, tr(5250, 5246, 5222)), [])

    def test_missing_data(self):
        self.assertEqual(today.points(mk(foreign=None, up=None), None, {}), [])

    def test_particle(self):
        p = today.points(mk(chg=-1, up=400, down=420), {"chg": 1.0}, {})
        self.assertEqual(p[-1]["title"], "코스닥이 코스피보다 2.0%p 강해요")


if __name__ == "__main__":
    unittest.main()
