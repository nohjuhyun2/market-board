"""알림 예약 실행 (Vercel Cron, GET /api/cron?job=...).

GitHub Actions 예약(schedule)이 몇 시간씩 늦거나 빠져서(2026-12 확인) 버셀 예약으로 옮겼다.
예약 시각은 vercel.json의 crons에 있다. 무료 요금제라 예약 하나는 하루 한 번만 돌고,
정한 시간대 안 아무 때나(최대 59분 늦게) 실행된다. 그래서 1시간 알림은 시간마다 예약을 따로 둔다.

  job=hour     1시간 대응 알림 (alerts/run.py)      평일 KST 09~15시
  job=kr       국장 마감 브리핑 (alerts/daily.py kr)  평일 KST 16시
  job=us       미국장 마감 브리핑 (alerts/daily.py us) 화~토 KST 08시
  job=concept  오늘의 주식 개념 (alerts/concept.py)   평일 KST 19시

확인용으로 force=1(장이 닫혀 있어도 보내기), dry=1(보내지 않고 결과만 받기)을 붙일 수 있다.
CRON_SECRET 환경변수가 있으면 버셀 예약이 'Authorization: Bearer <값>'을 붙여 부른다. 값이 맞지 않으면 거절한다.
"""
import contextlib
import hmac
import io
import json
import os
import sys
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ALERTS = Path(__file__).resolve().parent.parent / "alerts"
sys.path.insert(0, str(ALERTS))


def _run(job, force, dry):
    if job == "hour":
        import run as mod
        argv = []
    elif job in ("kr", "us"):
        import daily as mod
        argv = [job]
    elif job == "concept":
        import concept as mod
        argv = []
    else:
        return None
    if force and job != "concept":
        argv.append("--force")
    if dry:
        argv.append("--dry-run")
    return mod.main(argv)


class handler(BaseHTTPRequestHandler):
    def _json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        secret = os.environ.get("CRON_SECRET", "")
        if not secret:
            return self._json(500, {"error": "CRON_SECRET이 설정되지 않았습니다"})
        got = self.headers.get("Authorization", "")
        if not hmac.compare_digest(got.encode(), f"Bearer {secret}".encode()):
            return self._json(401, {"error": "unauthorized"})

        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        job = q.get("job", [""])[0]
        force = q.get("force", [""])[0] == "1"
        dry = q.get("dry", [""])[0] == "1"

        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                code = _run(job, force, dry)
        except Exception:
            print(out.getvalue())
            traceback.print_exc()
            return self._json(500, {"job": job, "error": traceback.format_exc(limit=3), "log": out.getvalue()[-4000:]})
        log = out.getvalue()
        print(log)                                   # 버셀 로그에도 남긴다
        if code is None:
            return self._json(400, {"error": "job은 hour, kr, us, concept 중 하나"})
        return self._json(200 if code == 0 else 502, {"job": job, "ok": code == 0, "log": log[-4000:]})
