"""네이버 증권 공개 JSON에서 지수·종목·환율·금리 시세를 받는다 (브리핑과 1시간 알림이 같이 쓴다).

일반 HTTP 요청(User-Agent·Referer만 붙임)으로 받는다. 봇 차단을 우회하는 방법은 쓰지 않는다.
공식 제공 API가 아니라서 형식이 바뀌거나 막힐 수 있다. 막히면 그 칸만 비우고 나머지는 계속한다.

코드 표기
  · 국내 지수: KOSPI, KOSDAQ           · 국내 종목: 005930
  · 해외 지수: .IXIC(나스닥) .INX(S&P 500) .DJI(다우) .SOX(필라델피아 반도체) .VIX
  · 해외 종목·ETF: NVDA.O(나스닥), JPM(뉴욕), XLK(ETF)
  · 환율: FX_USDKRW                    · 금리: US10YT=RR(미 국채 10년)
"""
import json
import re
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

TIMEOUT = 12
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131 Safari/537.36",
           "Referer": "https://m.stock.naver.com/"}
KST = ZoneInfo("Asia/Seoul")
NUM_RE = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?")
FALLING = {"FALLING", "LOWER_LIMIT"}


def get(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read().decode("utf-8"))


def num(s):
    if s is None:
        return None
    m = NUM_RE.search(str(s))
    return float(m.group().replace(",", "")) if m else None


def signed_ratio(row):
    """등락률. 네이버는 국내 값에 부호를 빼고 주는 경우가 있어 상승·하락 표시로 부호를 붙인다."""
    v = num(row.get("fluctuationsRatio"))
    if v is None:
        return None
    kind = (row.get("compareToPreviousPrice") or row.get("fluctuationsType") or {}).get("name")
    return -abs(v) if kind in FALLING else abs(v)


def _day(text):
    return str(text or "")[:10]


def kind_of(code):
    if code in ("KOSPI", "KOSDAQ"):
        return "kr_index"
    if re.fullmatch(r"\d{6}", code):
        return "kr_stock"
    if code.startswith("."):
        return "world_index"
    if code.startswith("FX_"):
        return "fx"
    if code.endswith("=RR"):
        return "bond"
    return "world_stock"


# ---------- 지금 값 ----------

def now(code):
    """지금(또는 마지막) 가격과 등락률. {'price','chg','status','at','name'}"""
    k = kind_of(code)
    if k == "kr_index":
        b = get(f"https://m.stock.naver.com/api/index/{code}/basic")
    elif k == "kr_stock":
        b = get(f"https://m.stock.naver.com/api/stock/{code}/basic")
    elif k == "world_index":
        b = get(f"https://api.stock.naver.com/index/{urllib.parse.quote(code)}/basic")
    elif k == "world_stock":
        b = get(f"https://api.stock.naver.com/stock/{urllib.parse.quote(code)}/basic")
    else:
        rows = series(code, 2)
        if not rows:
            return None
        return {"price": rows[0]["close"], "chg": rows[0]["chg"], "status": "CLOSE", "at": rows[0]["date"], "name": code}
    return {"price": num(b.get("closePrice")), "chg": signed_ratio(b), "status": b.get("marketStatus"),
            "at": b.get("localTradedAt"), "name": b.get("stockName") or b.get("indexName") or code}


# ---------- 일별 시계열 ----------

def series(code, n=60):
    """일별 종가, 최근 날짜가 앞. [{'date','close','chg'}]
    해외는 오늘 장이 끝난 직후 목록에 아직 없을 수 있어, 지금 값(basic)이 더 새 날짜면 앞에 붙인다."""
    k = kind_of(code)
    q = urllib.parse.quote(code)
    if k == "kr_index":
        rows = get(f"https://m.stock.naver.com/api/index/{code}/price?pageSize={n}&page=1")
    elif k == "kr_stock":
        rows = get(f"https://m.stock.naver.com/api/stock/{code}/price?pageSize={n}&page=1")
    elif k == "world_index":
        rows = get(f"https://api.stock.naver.com/index/{q}/price?pageSize={n}&page=1")
    elif k == "world_stock":
        rows = get(f"https://api.stock.naver.com/stock/{q}/price?pageSize={n}&page=1")
    elif k == "fx":
        rows = get("https://m.stock.naver.com/front-api/marketIndex/prices?category=exchange"
                   f"&reutersCode={q}&page=1&pageSize={max(n, 10)}").get("result") or []
    else:
        rows = get(f"https://api.stock.naver.com/marketindex/bond/{q}/prices?page=1&pageSize={n}")
    out = [{"date": _day(r.get("localTradedAt")), "close": num(r.get("closePrice")), "chg": signed_ratio(r)}
           for r in rows if num(r.get("closePrice")) is not None]
    if k in ("world_index", "world_stock"):
        b = now(code)
        if b and b["price"] is not None and b["status"] == "CLOSE" and _day(b["at"]) > (out[0]["date"] if out else ""):
            out.insert(0, {"date": _day(b["at"]), "close": b["price"], "chg": b["chg"]})
    return out


def trend(code, n=60):
    """시계열에서 흐름 지표를 만든다: 하루·5일·20일 등락, 20일선과의 거리."""
    rows = series(code, n)
    if len(rows) < 2:
        return None
    closes = [r["close"] for r in rows]
    last = closes[0]
    ma20 = sum(closes[:20]) / len(closes[:20])
    back = lambda d: (last / closes[d] - 1) * 100 if len(closes) > d else None
    chg = rows[0]["chg"] if rows[0]["chg"] is not None else back(1)
    return {"code": code, "date": rows[0]["date"], "last": last, "prev": closes[1], "chg": chg,
            "chg5": back(5), "chg20": back(20), "ma20": ma20, "gap20": (last / ma20 - 1) * 100}


# ---------- 국내 장 정보 ----------

def kr_market(code):
    """코스피·코스닥: 종가, 투자자별 순매수(억원, 장중엔 잠정), 프로그램, 상승·하락 종목 수, 52주 범위."""
    b = get(f"https://m.stock.naver.com/api/index/{code}/basic")
    integ = get(f"https://m.stock.naver.com/api/index/{code}/integration")
    tot = {i.get("code"): i.get("value") for i in integ.get("totalInfos") or []}
    deal, prog, ud = (integ.get("dealTrendInfo") or {}, integ.get("programTrendInfo") or {},
                      integ.get("upDownStockInfo") or {})
    return {
        "code": code, "name": b.get("stockName") or code, "close": num(b.get("closePrice")),
        "chg": signed_ratio(b), "status": b.get("marketStatus"), "date": deal.get("bizdate"),
        "individual": num(deal.get("personalValue")), "foreign": num(deal.get("foreignValue")),
        "organ": num(deal.get("institutionalValue")),
        "program": num(prog.get("indexTotalReal")), "programArb": num(prog.get("indexDifferenceReal")),
        "programNonArb": num(prog.get("indexBiDifferenceReal")),
        "up": num(ud.get("riseCount")), "upper": num(ud.get("upperCount")), "down": num(ud.get("fallCount")),
        "lower": num(ud.get("lowerCount")), "flat": num(ud.get("steadyCount")),
        "high52": num(tot.get("highPriceOf52Weeks")), "low52": num(tot.get("lowPriceOf52Weeks")),
        "value": won(tot.get("accumulatedTradingValue")),
    }


def won(text):
    """'18,468,551백만' → '18.5조'."""
    v = num(text)
    if v is None:
        return None
    if "백만" in str(text):
        v *= 1e6
    return f"{v / 1e12:.1f}조" if v >= 1e12 else f"{v / 1e8:,.0f}억"


def kr_minutes(code, day=None):
    """국내 지수·종목의 오늘 정규장 1분봉. [{"t": epoch초, "c": 가격}] (오래된 것이 앞)."""
    day = day or datetime.now(KST).strftime("%Y%m%d")
    kind = "index" if code in ("KOSPI", "KOSDAQ") else "item"
    rows = get(f"https://api.stock.naver.com/chart/domestic/{kind}/{code}/minute"
               f"?startDateTime={day}0900&endDateTime={day}1530")  # 정규장만 (시간외 단일가 제외)
    out = []
    for r in rows:
        try:
            t = datetime.strptime(r["localDateTime"], "%Y%m%d%H%M%S").replace(tzinfo=KST)
            out.append({"t": int(t.timestamp()), "c": float(r["currentPrice"])})
        except (KeyError, ValueError, TypeError):
            continue
    return out
