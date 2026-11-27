"""종목 정보 API (Vercel 서버리스 함수, GET /api/stock?code=...).

네이버 증권 모바일 API에서 종목 기본 시세와 종합 정보를 받아 내려준다.
  · 국내: code = 6자리 종목코드 (예: 005930)
  · 해외: code = 네이버 로이터 코드 (예: NVDA.O)
응답: {"code", "nation", "basic": {...}, "integration": {...}, "fetchedAt"}

네이버 API는 공식 제공이 아니라서 형식이 바뀌거나 막힐 수 있다.
첫 버전은 원본 필드를 거의 그대로 내려주고, 화면을 만들면서 필요한 필드만 추린다.
"""
import json
import re
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler

from curl_cffi import requests as creq

TIMEOUT = 10
CACHE_OK = "public, max-age=0, s-maxage=60, stale-while-revalidate=300"
DOMESTIC_RE = re.compile(r"^\d{6}$")
OVERSEAS_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,15}$")
HEADERS = {"Referer": "https://m.stock.naver.com/"}


def _get(session, url):
    r = session.get(url, headers=HEADERS, timeout=TIMEOUT)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {url.split('?')[0]}")
    return r.json()


def fetch_stock(session, code):
    if DOMESTIC_RE.match(code):
        base = f"https://m.stock.naver.com/api/stock/{code}"
        nation = "KOR"
    else:
        base = f"https://api.stock.naver.com/stock/{urllib.parse.quote(code)}"
        nation = "OVERSEAS"
    out = {"code": code, "nation": nation, "fetchedAt": int(time.time())}
    for part in ("basic", "integration"):
        try:
            out[part] = _get(session, f"{base}/{part}")
        except Exception as e:
            out[part] = None
            out.setdefault("errors", {})[part] = str(e)
    return out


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
        code = q.get("code", [""])[0].strip().upper()
        if not (DOMESTIC_RE.match(code) or OVERSEAS_RE.match(code)):
            return self._json(400, {"error": "code가 필요합니다 (예: 005930, NVDA.O)"}, "no-store")
        with creq.Session(impersonate="chrome") as session:
            data = fetch_stock(session, code)
        failed = "errors" in data
        status = 502 if (data.get("basic") is None and data.get("integration") is None) else 200
        self._json(status, data, "no-store" if failed else CACHE_OK)

    def log_message(self, *a):
        pass
