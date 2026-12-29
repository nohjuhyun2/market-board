"""종목 정보 API (Vercel 서버리스 함수).

  GET /api/stock?codes=005930,NVDA.O,...   목록용: 종목마다 시세와 핵심 지표 (최대 30개, 병렬)
  GET /api/stock?code=005930               상세용: 투자지표, 매매동향, 목표주가·리포트, 동종업종

종목 코드
  · 국내: 6자리 종목코드 (예: 005930)
  · 미국: 네이버 코드. 나스닥은 끝에 .O (NVDA.O), 뉴욕거래소는 티커만 (JPM, KO, BRKb)

데이터는 네이버 증권 모바일 API에서 받는다. 공식 제공이 아니라서 형식이 바뀌거나 막힐 수 있다.
일반 HTTP 요청(User-Agent·Referer만 붙임)으로 받는다. 봇 차단을 우회하는 방법(TLS 흉내 등)은 쓰지 않는다.
(2026-12: 예전엔 curl_cffi로 Chrome TLS 지문을 흉내 냈는데, 일반 요청으로도 같은 값이 와서 바꿨다. 알림 naver.py와 같은 방식)
차트는 이 API가 아니라 /api/chart(Yahoo)로 그린다. 응답의 yahoo 필드가 그 심볼이다.
"""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler

TIMEOUT = 10
MAX_CODES = 30
WORKERS = 8
CACHE_OK = "public, max-age=0, s-maxage=60, stale-while-revalidate=300"
CACHE_DEGRADED = "public, max-age=0, s-maxage=10, stale-while-revalidate=60"
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131 Safari/537.36",
           "Referer": "https://m.stock.naver.com/"}
DOMESTIC_RE = re.compile(r"^\d{6}$")
OVERSEAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,15}$")
NUM_RE = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?")
UNIT_RE = re.compile(r"([-+]?\d[\d,]*(?:\.\d+)?)\s*(조|억|만)")
RESEARCH_URL = "https://finance.naver.com/research/company_read.naver?nid={}"


# ---------- 공통 ----------

def _get(url):
    """스레드마다 따로 부를 수 있게 세션 없이 일반 요청으로 받는다."""
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}") from None


def _base(code):
    if DOMESTIC_RE.match(code):
        return f"https://m.stock.naver.com/api/stock/{code}"
    return f"https://api.stock.naver.com/stock/{urllib.parse.quote(code)}"


def num(s):
    """'179,500' · '5.64배' · '-0.66' · '3.45%' → 숫자. 없으면 None."""
    if s is None:
        return None
    m = NUM_RE.search(str(s))
    return float(m.group().replace(",", "")) if m else None


def amount_eok(s):
    """'1,049조 4,070억' · '3조 5,822억 USD' · '46.6억 USD' → 억 단위 숫자 (정렬용)."""
    if not s:
        return None
    parts = UNIT_RE.findall(str(s))
    if not parts:
        return num(s)
    factor = {"조": 10000, "억": 1, "만": 0.0001}
    return sum(float(v.replace(",", "")) * factor[u] for v, u in parts)


def _sign(compare):
    """네이버 compareToPreviousPrice → +1 / -1 / 0."""
    name = (compare or {}).get("name", "")
    if "RISING" in name or "UPPER" in name:
        return 1
    if "FALLING" in name or "LOWER" in name:
        return -1
    return 0


def _signed(value, compare):
    """크기만 오는 값에 상승·하락 부호를 붙인다. 이미 부호가 있으면 그대로 쓴다."""
    v = num(value)
    if v is None:
        return None
    if str(value).strip().startswith(("-", "+")):
        return v
    s = _sign(compare)
    return abs(v) * s if s else v


def _infos(rows):
    return {r.get("code"): r for r in (rows or []) if isinstance(r, dict)}


def _yahoo_symbol(code, basic):
    if DOMESTIC_RE.match(code):
        ex = ((basic or {}).get("stockExchangeType") or {}).get("code")
        return code + (".KQ" if ex == "KQ" else ".KS")
    sym = (basic or {}).get("symbolCode") or code.split(".")[0]
    return re.sub(r"[ .]", "-", sym.strip())          # BRK B → BRK-B


# ---------- 목록 행 ----------

def _row(code, basic, totals):
    """basic(시세)과 지표 목록(totals: code → {key, value})으로 표 한 줄을 만든다."""
    compare = basic.get("compareToPreviousPrice")
    exchange = (basic.get("stockExchangeType") or {}).get("name") or basic.get("stockExchangeName")
    currency = ((basic.get("currencyType") or {}).get("code")
                or ("KRW" if DOMESTIC_RE.match(code) else "USD"))
    val = lambda k: (totals.get(k) or {}).get("value")
    return {
        "code": code,
        "nation": "KOR" if DOMESTIC_RE.match(code) else "US",
        "name": basic.get("stockName"),
        "exchange": exchange,
        "currency": currency,
        "yahoo": _yahoo_symbol(code, basic),
        "price": num(basic.get("closePrice")),
        "change": _signed(basic.get("compareToPreviousClosePrice"), compare),
        "changePct": _signed(basic.get("fluctuationsRatio"), compare),
        "marketStatus": basic.get("marketStatus"),
        "tradedAt": basic.get("localTradedAt"),
        "marketCap": {"text": val("marketValue"), "value": amount_eok(val("marketValue"))},
        "per": num(val("per")),
        "pbr": num(val("pbr")),
        "dividendYield": num(val("dividendYieldRatio")),
        "eps": num(val("eps")),                 # 적정 가격 밴드 계산용 (bands.json)
        "cnsEps": num(val("cnsEps")),           # 국내만 있음 (추정EPS)
        "bps": num(val("bps")),
        "high52": num(val("highPriceOf52Weeks")),
        "low52": num(val("lowPriceOf52Weeks")),
        "naverUrl": basic.get("endUrl"),
    }


def summary(code):
    """목록용. 국내는 basic + integration(지표), 미국은 basic 하나에 지표가 들어 있다."""
    basic = _get(_base(code) + "/basic")
    if DOMESTIC_RE.match(code):
        totals = _infos(_get(_base(code) + "/integration").get("totalInfos"))
    else:
        totals = _infos(basic.get("stockItemTotalInfos"))
    return _row(code, basic, totals)


# ---------- 상세 ----------

def _peer(p):
    code = p.get("reutersCode") or p.get("itemCode")
    compare = p.get("compareToPreviousPrice")
    return {
        "code": code,
        "name": p.get("stockName"),
        "price": num(p.get("closePrice")),
        "changePct": _signed(p.get("fluctuationsRatio"), compare),
        "nation": "KOR" if code and DOMESTIC_RE.match(code) else "US",
    }


def detail(code):
    basic = _get(_base(code) + "/basic")
    integ = _get(_base(code) + "/integration")
    kr = bool(DOMESTIC_RE.match(code))
    total_rows = integ.get("totalInfos") if kr else basic.get("stockItemTotalInfos")
    out = _row(code, basic, _infos(total_rows))
    out["indicators"] = [{"code": r.get("code"), "label": r.get("key"), "value": r.get("value")}
                         for r in (total_rows or []) if isinstance(r, dict)]

    c = integ.get("consensusInfo") or {}
    out["consensus"] = {
        "targetMean": num(c.get("priceTargetMean")),
        "targetHigh": num(c.get("priceTargetHigh")),
        "targetLow": num(c.get("priceTargetLow")),
        "recommMean": num(c.get("recommMean")),
        "date": c.get("createDate"),
    } if c else None

    if kr:
        out["dealTrend"] = [{
            "date": d.get("bizdate"),
            "close": num(d.get("closePrice")),
            "foreign": num(d.get("foreignerPureBuyQuant")),
            "organ": num(d.get("organPureBuyQuant")),
            "individual": num(d.get("individualPureBuyQuant")),
            "foreignRatio": d.get("foreignerHoldRatio"),
        } for d in (integ.get("dealTrendInfos") or [])]
        out["reports"] = [{
            "title": r.get("tit"), "broker": r.get("bnm"), "date": r.get("wdt"),
            "url": RESEARCH_URL.format(r.get("id")),
        } for r in (integ.get("researches") or [])]
        peers = integ.get("industryCompareInfo") or []
        out["industry"] = integ.get("industryCode")
    else:
        out["overview"] = integ.get("corporateOverview") or (integ.get("summaries") or {}).get("summary")
        ic = integ.get("industryCompareInfo") or {}
        peers = ic.get("globalStocks") or [] if isinstance(ic, dict) else []
    out["peers"] = [_peer(p) for p in peers if isinstance(p, dict) and p.get("reutersCode") != code][:8]
    out["fetchedAt"] = int(time.time())
    return out


# ---------- 핸들러 ----------

def _valid(code):
    return bool(DOMESTIC_RE.match(code) or OVERSEAS_RE.match(code))


class handler(BaseHTTPRequestHandler):
    def _json(self, status, payload, cache):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        one = q.get("code", [""])[0].strip()
        many = [c.strip() for c in q.get("codes", [""])[0].split(",") if c.strip()][:MAX_CODES]

        if one:
            if not _valid(one):
                return self._json(400, {"error": "잘못된 code (예: 005930, NVDA.O, JPM)"}, "no-store")
            try:
                return self._json(200, detail(one), CACHE_OK)
            except Exception as e:
                return self._json(502, {"code": one, "error": str(e)}, "no-store")

        if many:
            if not all(_valid(c) for c in many):
                return self._json(400, {"error": "잘못된 codes"}, "no-store")

            def safe(code):
                try:
                    return summary(code)
                except Exception as e:
                    return {"code": code, "error": str(e)}

            with ThreadPoolExecutor(max_workers=WORKERS) as pool:
                items = list(pool.map(safe, many))
            failed = any("error" in it for it in items)
            return self._json(200, {"items": items, "serverTime": int(time.time())},
                              CACHE_DEGRADED if failed else CACHE_OK)

        self._json(400, {"error": "code 또는 codes 파라미터가 필요합니다"}, "no-store")

    def log_message(self, *a):
        pass
