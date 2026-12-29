"""사이트 첫 화면 데이터 (Vercel 서버리스 함수).

  GET /api/today?part=market   오늘의 한 줄, 지수, 투자 포인트(최대 3개), 뉴스 — 가볍고 5분 캐시
  GET /api/today?part=picks    볼 만한 종목 (alerts/picks.py) — 300종목을 살펴 무겁고 30분 캐시

국장만 다룬다. 포인트는 숫자에서 규칙으로 뽑은 확인거리이고 매매 권유가 아니다.
"""
import json
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ALERTS = Path(__file__).resolve().parent.parent / "alerts"
sys.path.insert(0, str(ALERTS))
import daily  # noqa: E402
import naver  # noqa: E402
import picks  # noqa: E402

CACHE = {"market": "public, max-age=0, s-maxage=300, stale-while-revalidate=600",
         "picks": "public, max-age=0, s-maxage=1800, stale-while-revalidate=43200"}


# ---------- 문장 (네트워크 없음, alerts/test_today.py) ----------

def amount(v):
    """억원 → '1.7조 원' / '5,294억 원' (부호 없이)."""
    v = abs(v)
    return f"{v / 10000:.1f}조 원" if v >= 10000 else f"{v:,.0f}억 원"


def headline(m, is_open):
    """코스피 한 줄."""
    c = m["chg"]
    if abs(c) < 0.1:
        s = "코스피는 거의 그대로예요." if is_open else "코스피는 거의 그대로 끝났어요."
    else:
        word = ("오르는" if c > 0 else "내리는") if is_open else ("올랐어요" if c > 0 else "내렸어요")
        s = f"코스피가 {abs(c):.2f}% {word}" + (" 중이에요." if is_open else ".")
    who = [("외국인", m["foreign"]), ("기관", m["organ"]), ("개인", m["individual"])]
    if any(v is None for _, v in who):
        return s
    buy, sell = [n for n, v in who if v > 0], [n for n, v in who if v < 0]
    if buy and sell:
        s += f" {'·'.join(buy)}이 사고 {'·'.join(sell)}이 {'팔고 있어요' if is_open else '팔았어요'}."
    return s


def points(kospi, kosdaq, tr, limit=3):
    """[{'title','check'}] 중요한 순서로 limit개까지."""
    out = []
    add = lambda t, c: out.append({"title": t, "check": c})
    c, f, o, i = (kospi[k] for k in ("chg", "foreign", "organ", "individual"))
    if None not in (f, o, i):
        big = f + o
        if c <= -0.3 and big > 0:
            add("내리는데 외국인·기관은 샀어요", f"둘이 합쳐 {amount(big)} 순매수. 다음 거래일에도 사는지 보세요.")
        elif c >= 0.3 and big < 0:
            add("오르는데 외국인·기관은 팔았어요", f"둘이 합쳐 {amount(big)} 순매도. 개인 힘으로 오른 거라 이어지는지 보세요.")
        elif c >= 0.3 and big > 0:
            add("외국인·기관이 끌어올렸어요", f"둘이 합쳐 {amount(big)} 순매수. 매수가 며칠 이어지는지 보세요.")
        elif c <= -0.3 and big < 0:
            add("외국인·기관이 팔아서 내렸어요", f"둘이 합쳐 {amount(big)} 순매도. 파는 양이 줄어드는지 보세요.")
    up, down = kospi["up"], kospi["down"]
    if up is not None and down and up + down > 0:
        r = up / (up + down + (kospi["flat"] or 0)) * 100
        if c > 0.3 and r < 45:
            add(f"지수는 올랐는데 오른 종목은 {r:.0f}%뿐이에요", "큰 종목 몇 개가 끌어올린 장이에요. 내 종목은 따로 확인하세요.")
        elif c < -0.3 and r > 50:
            add(f"지수는 내렸는데 오른 종목이 {r:.0f}%예요", "큰 종목만 약했어요. 시장 전체가 나빠진 건 아니에요.")
        elif r <= 30:
            add(f"오른 종목이 {r:.0f}%뿐이에요", "거의 다 같이 내린 날이에요. 내 종목만의 문제인지 구분해서 보세요.")
        elif r >= 70:
            add(f"오른 종목이 {r:.0f}%예요", "거의 다 같이 오른 날이에요. 많이 오른 종목을 뒤쫓아 사는 건 조심하세요.")
    s = tr.get("KOSPI")
    cross = daily.crossed_ma20(s)
    if cross == "down":
        add("코스피가 20일 평균 아래로 내려왔어요", "단기 흐름이 꺾였는지 며칠 지켜보세요.")
    elif cross == "up":
        add("코스피가 20일 평균 위로 올라왔어요", "며칠 버티면 흐름이 좋아진 신호로 볼 수 있어요.")
    elif s and s["gap20"] >= 8:
        add(f"코스피가 20일 평균보다 {s['gap20']:.0f}% 높아요", "짧은 기간에 많이 올랐어요. 한 번에 사지 말고 나눠 사세요.")
    elif s and s["gap20"] <= -8:
        add(f"코스피가 20일 평균보다 {abs(s['gap20']):.0f}% 낮아요", "짧은 기간에 많이 내렸어요. 내린 이유가 끝났는지 먼저 보세요.")
    sox = tr.get(".SOX")
    if sox and sox["chg"] is not None and abs(sox["chg"]) >= 2:
        add(f"미국 반도체 지수가 {abs(sox['chg']):.1f}% {'올랐어요' if sox['chg'] > 0 else '내렸어요'}",
            "삼성전자·SK하이닉스가 영향을 받기 쉬워요.")
    fx = tr.get("FX_USDKRW")
    if fx and fx["chg"] is not None and abs(fx["chg"]) >= 0.7:
        add(f"원/달러 환율이 {abs(fx['chg']):.1f}% {'올랐어요' if fx['chg'] > 0 else '내렸어요'}",
            "환율이 크게 움직이면 외국인 매매가 바뀌기 쉬워요.")
    if kosdaq and kosdaq["chg"] is not None and abs(c - kosdaq["chg"]) >= 1.5:
        a, b = ("코스피", "코스닥") if c > kosdaq["chg"] else ("코스닥", "코스피")
        add(f"{a}가 {b}보다 {abs(c - kosdaq['chg']):.1f}%p 강해요".replace("코스닥가", "코스닥이"),
            "돈이 한쪽으로 쏠린 날이에요.")
    return out[:limit]


# ---------- 모으기 ----------

def market():
    codes = ["KOSPI", "FX_USDKRW", ".IXIC", ".SOX"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        ks, kq, t = (pool.submit(naver.kr_market, "KOSPI"), pool.submit(daily.safe, naver.kr_market, "KOSDAQ"),
                     pool.submit(daily.trends, codes))
        kospi, kosdaq, tr = ks.result(), kq.result(), t.result()
    is_open = kospi["status"] == "OPEN"
    s = tr.get("KOSPI")
    day = s["date"] if s else None
    items = daily.safe(daily.news, "코스피 장중" if is_open else "코스피 마감", 10) or []
    items = [n for n in items if not day or n["day"] == day][:3]      # 어제 장 기사가 섞이지 않게
    nums = [{"name": m["name"], "value": m["close"], "chg": m["chg"]} for m in (kospi, kosdaq) if m]
    nums += [{"name": n, "value": tr[k]["last"], "chg": tr[k]["chg"]}
             for k, n in (("FX_USDKRW", "원/달러"), (".IXIC", "나스닥")) if tr.get(k)]
    return {"date": day, "open": is_open, "headline": headline(kospi, is_open),
            "numbers": nums, "points": points(kospi, kosdaq, tr), "news": items, "at": int(time.time())}


class handler(BaseHTTPRequestHandler):
    def _json(self, status, payload, cache="no-store"):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        part = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("part", [""])[0]
        fn = {"market": market, "picks": picks.build}.get(part)
        if not fn:
            return self._json(400, {"error": "part는 market 또는 picks"})
        try:
            return self._json(200, fn(), CACHE[part])
        except Exception as e:
            print(f"[실패] {part}: {type(e).__name__} {e}")
            return self._json(502, {"error": "시세를 받지 못했습니다"})

    def log_message(self, *a):
        pass
