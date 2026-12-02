"""claude.ai 아티팩트용 시세 스냅샷 만들기.

아티팩트는 외부 서버로 요청을 보낼 수 없어서 /api/chart, /api/stock을 부를 수 없다.
그래서 같은 API 코드(../api)를 로컬에서 직접 돌려 지금 시점 데이터를 data.json으로 저장하고,
아티팩트 페이지(page.html)는 이 파일만 읽는다. 실시간판은 Vercel 배포 쪽이 맡는다.

실행 (curl_cffi가 든 Python 3.9+):
  python3 -m venv /tmp/mb-venv && /tmp/mb-venv/bin/pip install "curl_cffi>=0.13,<0.18"
  /tmp/mb-venv/bin/python artifact/build.py        # market-board 폴더에서
그다음 Claude에게 "아티팩트 시세 갱신해줘"라고 하면 data.json만 다시 올린다.
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))
import chart  # noqa: E402
import stock  # noqa: E402
from curl_cffi import requests as creq  # noqa: E402

# page.html의 기본값과 같게 유지한다.
INDICES = ["^IXIC", "^GSPC", "^DJI", "^KS11", "^KQ11", "^VIX"]
STOCKS = ["005930", "000660", "373220", "207940", "005380", "000270", "068270", "105560", "035420", "035720",
          "NVDA.O", "AAPL.O", "MSFT.O", "GOOGL.O", "AMZN.O", "META.O", "TSLA.O", "AVGO.O", "JPM", "BRKb"]
RANGES = [("1d", "5m"), ("5d", "30m"), ("1mo", "1d"), ("6mo", "1d"), ("1y", "1wk")]


def safe(fn, code):
    try:
        return fn(code)
    except Exception as e:
        return {"code": code, "error": str(e)}


def main():
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=6) as pool:
        items = list(pool.map(lambda c: safe(stock.summary, c), STOCKS))
        details = dict(zip(STOCKS, pool.map(lambda c: safe(stock.detail, c), STOCKS)))
    print(f"종목 {len(items)}개, 상세 {len(details)}개 ({time.time() - t0:.0f}초)")

    symbols = INDICES + [d["yahoo"] for d in details.values() if d.get("yahoo")]
    charts = {}
    with creq.Session(impersonate="chrome") as session:
        for rng, interval in RANGES:
            box = charts[f"{rng}|{interval}"] = {}
            for sym in symbols:
                try:
                    box[sym] = chart.fetch(session, sym, rng, interval)
                except Exception as e:
                    box[sym] = {"symbol": sym, "error": str(e)}
                time.sleep(chart.GAP)
            bad = [s for s, v in box.items() if v.get("error") or v.get("price") is None]
            print(f"차트 {rng}: {len(box) - len(bad)}/{len(box)} 성공" + (f" (실패: {', '.join(bad)})" if bad else ""))

    out = {"fetchedAt": int(time.time()), "indices": INDICES, "stocks": STOCKS,
           "charts": charts, "list": items, "detail": details}
    path = Path(__file__).with_name("data.json")
    path.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"저장: {path} ({path.stat().st_size / 1024:.0f}KB, 총 {time.time() - t0:.0f}초)")


if __name__ == "__main__":
    main()
