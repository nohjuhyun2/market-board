"""볼 만한 종목의 성적 기록 (picks/history.json).

하루 한 번 이상 GitHub Actions(.github/workflows/picks.yml)가 돌린다. 같은 날 여러 번 돌아도 한 번만 적는다.
사이트는 이 파일을 읽어 '지난 종목 성적'을 보여 준다.

성적 계산: 목록은 장이 끝난 뒤에야 볼 수 있으니 '다음 거래일 종가에 샀다'고 치고,
거기서 5거래일·20거래일 뒤 종가까지의 등락을 코스피의 같은 기간 등락과 비교한다. 수수료·세금·배당은 넣지 않는다.

확인: python alerts/record.py --dry-run
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import naver  # noqa: E402
import picks  # noqa: E402

PATH = Path(__file__).resolve().parent.parent / "picks" / "history.json"
HORIZONS = (5, 20)


def ret(prices, days, day, horizon):
    """day 다음 거래일 종가 → 그로부터 horizon거래일 뒤 종가의 등락(%). 아직 날이 안 됐으면 None.
    prices: 날짜 → 종가, days: 거래일 목록(오래된 것이 앞)."""
    if day not in days:
        return None
    i = days.index(day) + 1
    if i + horizon >= len(days):
        return None
    a, b = prices.get(days[i]), prices.get(days[i + horizon])
    return (b / a - 1) * 100 if a and b else None


def add(history, today):
    """오늘 목록을 더한다. 이미 있으면 False (먼저 적은 것을 바꾸지 않는다)."""
    if any(d["date"] == today["date"] for d in history["days"]):
        return False
    history["days"].append({"date": today["date"],
                            "picks": [{k: p[k] for k in ("code", "name", "close")} for p in today["picks"]]})
    history["days"].sort(key=lambda d: d["date"])
    return True


def closed_prices(code, last_day):
    """날짜 → 종가. 장중 값이 종가로 섞이지 않게 기준일 뒤는 뺀다."""
    return {r["date"]: r["close"] for r in naver.series(code, 60) if r["date"] <= last_day}


def fill(history, last_day):
    """날이 찬 성적을 채운다. 채운 개수를 돌려준다."""
    kospi = closed_prices("KOSPI", last_day)
    days, cache, n = sorted(kospi), {}, 0
    for d in history["days"]:
        for h in HORIZONS:
            base = ret(kospi, days, d["date"], h)
            if base is None:
                continue
            for p in d["picks"]:
                if f"r{h}" in p:
                    continue
                if p["code"] not in cache:
                    cache[p["code"]] = closed_prices(p["code"], last_day)
                v = ret(cache[p["code"]], days, d["date"], h)
                if v is not None:
                    p[f"r{h}"], p[f"k{h}"] = round(v, 2), round(base, 2)
                    n += 1
    return n


def main(argv=None):
    dry = "--dry-run" in (argv if argv is not None else sys.argv[1:])
    history = json.loads(PATH.read_text(encoding="utf-8")) if PATH.exists() else {"days": []}
    today = picks.build()
    new, filled = add(history, today), fill(history, today["date"])
    print(f"{today['date']} 목록 {len(today['picks'])}개 {'추가' if new else '이미 있음'}, 성적 {filled}칸 채움")
    if not dry and (new or filled):
        PATH.parent.mkdir(exist_ok=True)
        PATH.write_text(json.dumps(history, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
