"""Market Board 시세 API (Vercel 서버리스 함수, GET /api/chart).

로컬 server.py(~/Documents/stock-dashboard)의 시세 로직을 옮긴 것이다.
응답 형식은 로컬판과 같다: {"data": {심볼: 시세}, "serverTime": 초, "cooldown": 초}

  · 해외 지수/종목 : Yahoo Finance chart API (일중 캔들 포함)
      Yahoo는 TLS 지문으로 봇을 거른다. 로컬판은 curl을 띄웠고,
      여기서는 curl_cffi로 Chrome의 TLS 지문을 흉내 낸다.
  · 국내 지수      : 네이버 실시간 (Yahoo 실패 시 가격 대체, 차트 없음)
  · 캐시          : Vercel CDN이 맡는다 (Cache-Control s-maxage / stale-while-revalidate).
      함수 메모리의 캐시·쿨다운은 같은 인스턴스가 재사용될 때만 효과가 있는 보조 장치다.
"""
import json
import re
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler

from curl_cffi import requests as creq

TTL = 60            # 인스턴스 메모리 캐시 유지(초)
GAP = 0.5           # 심볼 간 요청 간격(초)
COOLDOWN = 120      # 429를 만나면 이 시간 동안 Yahoo 호출 중단(초)
TIMEOUT = 12        # 외부 요청 하나의 제한 시간(초)
MAX_SYMBOLS = 20

# 정상 응답은 CDN에 60초 캐시, 만료 후 5분까지는 직전 값을 주면서 뒤에서 갱신한다.
CACHE_OK = "public, max-age=0, s-maxage=60, stale-while-revalidate=300"
# 일부 실패·쿨다운·직전 값이 섞인 응답은 짧게만 캐시해서 빨리 회복되게 한다.
CACHE_DEGRADED = "public, max-age=0, s-maxage=10, stale-while-revalidate=60"

NAVER_INDEX = {"^KS11": "KOSPI", "^KQ11": "KOSDAQ"}

# 입력 검사: 이상한 값으로 외부 API를 두드리거나 CDN 캐시가 쪼개지지 않게 한다.
SYMBOL_RE = re.compile(r"^[A-Za-z0-9.^=\-]{1,20}$")
RANGES = {"1d", "5d", "1mo", "3mo", "6mo", "ytd", "1y", "2y", "5y", "10y", "max"}
INTERVALS = {"1m", "2m", "5m", "15m", "30m", "60m", "90m", "1h", "1d", "5d", "1wk", "1mo", "3mo"}

_lock = threading.Lock()
_cache = {}             # (symbol, range, interval) -> (ts, payload)
_cooldown_until = 0.0


class HttpError(Exception):
    def __init__(self, code):
        super().__init__(f"HTTP {code}")
        self.code = code


def _get(session, url, headers=None):
    r = session.get(url, headers=headers or {}, timeout=TIMEOUT)
    if r.status_code != 200:
        raise HttpError(r.status_code)
    return r.json()


def _naver_price(session, symbol):
    """국내 지수 실시간 가격. 차트 없이 현재가·등락만."""
    code = NAVER_INDEX.get(symbol)
    if not code:
        return None
    d = _get(session, f"https://polling.finance.naver.com/api/realtime/domestic/index/{code}",
             {"Referer": "https://finance.naver.com/"})
    rows = d.get("datas") or []
    if not rows:
        return None
    r = rows[0]
    num = lambda v: float(str(v).replace(",", ""))
    price = num(r["closePrice"])
    diff = num(r["compareToPreviousClosePrice"])
    return {"symbol": symbol, "price": price, "prevClose": price - diff,
            "change": diff, "changePct": num(r["fluctuationsRatio"]),
            "source": "naver", "points": [], "fetchedAt": int(time.time())}


def _yahoo(session, symbol, rng, interval):
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + urllib.parse.quote(symbol)
           + f"?range={rng}&interval={interval}&includePrePost=false")
    raw = _get(session, url)
    res = raw["chart"]["result"][0]
    meta = res["meta"]
    ts = res.get("timestamp") or []
    closes = (res.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
    pts = [{"t": t, "c": c} for t, c in zip(ts, closes) if c is not None]
    price = meta.get("regularMarketPrice") or (pts[-1]["c"] if pts else None)
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    return {
        "symbol": meta.get("symbol", symbol), "price": price, "prevClose": prev,
        "change": (price - prev) if (price is not None and prev) else None,
        "changePct": ((price - prev) / prev * 100) if (price is not None and prev) else None,
        "currency": meta.get("currency"), "tz": meta.get("exchangeTimezoneName"),
        "marketState": meta.get("marketState"),
        "dayHigh": meta.get("regularMarketDayHigh"), "dayLow": meta.get("regularMarketDayLow"),
        "points": pts, "source": "yahoo", "fetchedAt": int(time.time()),
    }


def _is_fresh(key):
    with _lock:
        hit = _cache.get(key)
        return bool(hit and time.time() - hit[0] < TTL)


def fetch(session, symbol, rng, interval):
    """캐시 → Yahoo → (국내 지수면) 네이버 → 직전 값 순으로 시도한다."""
    global _cooldown_until
    key = (symbol, rng, interval)
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < TTL:
            return hit[1]
        stale = hit[1] if hit else None
        cooling = now < _cooldown_until

    data = None
    if not cooling:
        try:
            data = _yahoo(session, symbol, rng, interval)
        except HttpError as e:
            if e.code in (429, 999):
                with _lock:
                    _cooldown_until = time.time() + COOLDOWN
        except Exception:
            pass

    if data is None and symbol in NAVER_INDEX:      # 국내 지수는 네이버로 대체
        try:
            nv = _naver_price(session, symbol)
            if nv:
                if stale and stale.get("points"):
                    nv["points"] = stale["points"]
                data = nv
        except Exception:
            pass

    if data is None:
        if stale:
            out = dict(stale)
            out["stale"] = True
            return out
        raise RuntimeError("시세를 가져오지 못했습니다")

    with _lock:
        _cache[key] = (time.time(), data)
    return data


class handler(BaseHTTPRequestHandler):
    def _json(self, code, payload, cache):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        symbols = [s for s in q.get("symbols", [""])[0].split(",") if s][:MAX_SYMBOLS]
        rng = q.get("range", ["1d"])[0]
        interval = q.get("interval", ["5m"])[0]
        if not symbols:
            return self._json(400, {"error": "symbols 파라미터가 필요합니다"}, "no-store")
        bad = [s for s in symbols if not SYMBOL_RE.match(s)]
        if bad or rng not in RANGES or interval not in INTERVALS:
            return self._json(400, {"error": "잘못된 symbols, range 또는 interval"}, "no-store")

        out, degraded, last_net = {}, False, 0.0
        with creq.Session(impersonate="chrome") as session:
            for sym in symbols:
                cached = _is_fresh((sym, rng, interval))
                if not cached and last_net:          # 외부 요청 사이에만 GAP을 둔다
                    time.sleep(max(0.0, GAP - (time.time() - last_net)))
                try:
                    out[sym] = fetch(session, sym, rng, interval)
                    degraded |= bool(out[sym].get("stale"))
                except Exception as e:
                    out[sym] = {"symbol": sym, "error": str(e)}
                    degraded = True
                if not cached:
                    last_net = time.time()
        with _lock:
            cooling = max(0, int(_cooldown_until - time.time()))
        degraded |= cooling > 0
        self._json(200, {"data": out, "serverTime": int(time.time()), "cooldown": cooling},
                   CACHE_DEGRADED if degraded else CACHE_OK)

    def log_message(self, *a):
        pass
