"""장 마감 브리핑. 국장은 마감 뒤(16:10), 미국장은 다음 날 아침(08:00)에 한 번씩 보낸다.

목적: 오늘 장이 어떻게 끝났고, 사람들(외국인·기관·개인, 공포 지표, 돈이 몰린 업종)이 어떻게 움직였는지 한눈에 본다.
결정은 사람이 한다. 마지막 '체크 포인트'는 숫자에서 규칙으로 뽑은 확인거리이고 매매 권유가 아니다.

담는 것
  · 지수와 최근 흐름 (5일·20일 등락, 20일선 위·아래, 52주 고점 대비)
  · 사람들의 동태
      국장: 투자자별 순매수(개인·외국인·기관, 억원), 프로그램 매매, 상승·하락 종목 수
      미국장: VIX(공포 지수), 미 10년물 금리, 섹터 ETF로 본 위험 선호, 반도체 지수
  · 오늘 크게 움직인 종목과 이유: 시장 전체 시총 상위에서 잡주를 빼고 고른다 (movers.py)
  · 관심 종목: 크게 움직인 종목과 밴드 위치 (holdings.json에 보유 종목을 적으면 그 종목을 먼저)
  · 뉴스: 구글 뉴스 RSS의 지난 24시간 헤드라인
  · 체크 포인트: 규칙으로 뽑은 확인거리

실행
  python alerts/daily.py kr            국장 브리핑 (오늘 장이 안 열렸으면 보내지 않는다)
  python alerts/daily.py us            미국장 브리핑
  python alerts/daily.py kr --dry-run  보내지 않고 화면에 찍는다
  python alerts/daily.py us --force    휴장일이어도 마지막 거래일 기준으로 만든다 (확인용)
시세는 네이버 증권(naver.py), 뉴스는 구글 뉴스 RSS. 한 칸이 실패해도 나머지는 보낸다.
"""
import argparse
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bands  # noqa: E402
import movers  # noqa: E402
import naver  # noqa: E402
import notify  # noqa: E402
import stock  # noqa: E402

KST = ZoneInfo("Asia/Seoul")
NY = ZoneInfo("America/New_York")
HOLDINGS_PATH = Path(__file__).resolve().parent / "holdings.json"
DOMESTIC_RE = re.compile(r"^\d{6}$")
WEEK = "월화수목금토일"

US_INDEX = {".IXIC": "나스닥", ".INX": "S&P 500", ".DJI": "다우", ".SOX": "필라델피아 반도체"}
US_SECTORS = {"XLK": "기술", "XLC": "통신", "XLY": "경기소비재", "XLF": "금융", "XLI": "산업재",
              "XLE": "에너지", "XLB": "소재", "XLV": "헬스케어", "XLP": "필수소비재",
              "XLU": "유틸리티"}
RISK_ON, RISK_OFF = ("XLK", "XLC", "XLY"), ("XLP", "XLU", "XLV")
NOTE = "숫자를 정리한 것이며 투자 권유가 아닙니다. 결정은 직접 하세요."
SITE = os.environ.get("SITE_URL", "https://market-board-woad.vercel.app").rstrip("/")


def site_links():
    return f"🔗 오늘의 포인트와 볼 만한 종목: {SITE}/"


# ---------- 공통 ----------

def safe(fn, *a, **kw):
    """한 칸이 실패해도 브리핑 전체가 멈추지 않게 한다."""
    try:
        return fn(*a, **kw)
    except Exception as e:
        print(f"[건너뜀] {getattr(fn, '__name__', fn)} {a}: {type(e).__name__} {e}")
        return None


def pct(v, digits=2):
    return "-" if v is None else f"{v:+.{digits}f}%"


def arrow(v):
    return "▲" if v and v > 0 else ("▼" if v and v < 0 else "–")


def eok(v):
    """억원 단위 숫자 → '+1.0조' / '-9,320억'."""
    if v is None:
        return "-"
    return f"{v / 10000:+.1f}조" if abs(v) >= 10000 else f"{v:+,.0f}억"


def money(v, cur):
    return f"{v:,.0f}원" if cur == "KRW" else f"{v:,.2f} USD"


def load_holdings():
    try:
        d = json.loads(HOLDINGS_PATH.read_text(encoding="utf-8"))
        return [str(c) for c in d.get("codes") or []]
    except FileNotFoundError:
        return []


def trends(codes):
    with ThreadPoolExecutor(max_workers=6) as pool:
        return dict(zip(codes, pool.map(lambda c: safe(naver.trend, c), codes)))


# ---------- 뉴스 ----------

KR_MARKET_WORDS = ("코스피", "코스닥", "양대증시", "국내 증시", "국내증시")


def _news_day(item):
    """기사 날짜(서울, YYYY-MM-DD). 없으면 None."""
    m = re.search(r"<pubDate>(.*?)</pubDate>", item)
    try:
        return parsedate_to_datetime(m.group(1)).astimezone(KST).strftime("%Y-%m-%d") if m else None
    except (TypeError, ValueError):
        return None


def news(query, n=5, exclude=()):
    """구글 뉴스 RSS (한국어). 지난 24시간, 비슷한 제목·광고성 글은 거른다.
    exclude: 제목에 이 말이 들어간 기사는 뺀다 (미국장 브리핑에 국장 마감 기사가 섞이지 않게)."""
    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(f"{query} when:1d")
           + "&hl=ko&gl=KR&ceid=KR:ko")
    req = urllib.request.Request(url, headers={"User-Agent": naver.HEADERS["User-Agent"]})
    with urllib.request.urlopen(req, timeout=15) as r:
        xml = r.read().decode("utf-8", "replace")
    out, seen = [], set()
    for item in re.findall(r"<item>(.*?)</item>", xml, re.S):
        title = html.unescape((re.search(r"<title>(.*?)</title>", item, re.S) or [None, ""])[1]).strip()
        link = (re.search(r"<link>(.*?)</link>", item, re.S) or [None, ""])[1].strip()
        src = html.unescape((re.search(r"<source[^>]*>(.*?)</source>", item, re.S) or [None, ""])[1]).strip()
        if src and title.endswith(f" - {src}"):
            title = title[: -len(src) - 3]
        key = re.sub(r"\W", "", title)[:20]
        if not title or key in seen or any(w in title for w in ("기부", "이벤트", "할인", "쿠폰", "광고", "추천주")):
            continue
        if any(w in title for w in exclude):
            continue
        seen.add(key)
        out.append({"title": title, "source": src, "link": link, "day": _news_day(item)})
        if len(out) >= n:
            break
    return out


# ---------- 관심 종목 ----------

def stock_rows(nation):
    """bands.json의 관심 종목 중 그 나라 종목의 시세·밴드 위치·수급. 보유 종목(holdings.json)을 앞에 둔다."""
    cfg = bands.load()
    held = set(load_holdings())
    codes = [c for c in cfg["stocks"] if (DOMESTIC_RE.match(c) is not None) == (nation == "KOR")]
    codes.sort(key=lambda c: c not in held)

    def one(c):
        try:
            return stock.detail(c)
        except Exception as e:
            return {"code": c, "error": str(e)}
    with ThreadPoolExecutor(max_workers=6) as pool:
        details = list(pool.map(one, codes))
    rows = []
    for d in details:
        if d.get("error") or not d.get("price"):
            continue
        band = bands.calc(cfg["stocks"][d["code"]], d)
        r = bands.rank(band, d["price"]) if band else None
        streak = None
        if d.get("dealTrend"):
            sgn = [1 if (x.get("foreign") or 0) > 0 else -1 for x in d["dealTrend"]]
            k = 0
            while k < len(sgn) and sgn[k] == sgn[0]:
                k += 1
            streak = sgn[0] * k
        rows.append({"code": d["code"], "name": d.get("name") or d["code"], "price": d["price"],
                     "currency": d.get("currency"), "chg": d.get("changePct"), "held": d["code"] in held,
                     "zone": cfg["zones"][r] if r is not None else None, "rank": r,
                     "deal": (d.get("dealTrend") or [None])[0], "foreignStreak": streak})
    return rows


# ---------- 문장 ----------

def trend_line(name, s, high52=None):
    if not s:
        return f"{name}: 흐름 데이터 없음"
    side = "위" if s["gap20"] >= 0 else "아래"
    line = (f"{name}: 5일 {pct(s['chg5'], 1)} · 20일 {pct(s['chg20'], 1)} · "
            f"20일선 {side} ({pct(s['gap20'], 1)})")
    if high52:
        line += f" · 52주 고점 대비 {pct((s['last'] / high52 - 1) * 100, 0)}"
    return line


def crossed_ma20(s):
    """오늘 20일선을 뚫었는지: 'down' / 'up' / None (어제 종가와 오늘 종가를 같은 20일선에 대어 본다)."""
    if not s:
        return None
    if s["last"] < s["ma20"] <= s["prev"]:
        return "down"
    if s["prev"] < s["ma20"] <= s["last"]:
        return "up"
    return None


def stock_section(rows):
    if not rows:
        return None
    held = [r for r in rows if r["held"]]
    pick = held or sorted(rows, key=lambda r: abs(r["chg"] or 0), reverse=True)[:5]
    title = "📌 보유 종목" if held else "👀 관심 종목 중 많이 움직인 5개"
    lines = []
    for r in pick:
        s = f"{r['name']} {money(r['price'], r['currency'])} {arrow(r['chg'])}{pct(r['chg'], 1)}"
        if r["zone"]:
            s += f" · {r['zone']['short']}({r['zone']['signal']})"
        if r["deal"] and r["deal"].get("foreign") is not None:
            s += f" · 외국인 {r['deal']['foreign']:+,.0f}주 기관 {(r['deal'].get('organ') or 0):+,.0f}주"
        if r["foreignStreak"] and abs(r["foreignStreak"]) >= 3:
            s += f" (외국인 {abs(r['foreignStreak'])}일 연속 {'순매수' if r['foreignStreak'] > 0 else '순매도'})"
        lines.append("· " + s)
    edge = [r for r in rows if r["rank"] in (0, 1, 3, 4) and r not in pick]
    if edge:
        lines.append("그 밖에 밴드 안·밖: " + ", ".join(f"{r['name']} {r['zone']['short']}" for r in edge))
    return title + "\n" + "\n".join(lines)


def news_section(items):
    if not items:
        return None
    return "📰 뉴스 (지난 24시간)\n" + "\n".join(f"· {n['title']} ({n['source']})" for n in items)


def checkpoint_section(points):
    if not points:
        points = ["눈에 띄는 신호 없음. 평소 계획대로 확인만."]
    return "🧭 체크 포인트 (규칙으로 뽑은 확인거리, 매매 권유 아님)\n" + "\n".join(f"· {p}" for p in points)


def held_points(rows):
    return [f"보유 {r['name']}: {r['zone']['label']} → 정해 둔 대응: {r['zone']['action']}"
            for r in rows if r["held"] and r["rank"] in (0, 4)]


def kr_points(mkts, tr, fx, rows):
    pts = []
    for m in mkts:
        if not m or m["chg"] is None:
            continue
        f, i, chg = m["foreign"], m["individual"], m["chg"]
        if f is not None and i is not None:
            if chg > 0 and f > 0 and i < 0:
                pts.append(f"{m['name']}: 외국인이 사고 개인이 판 상승 → 외국인 매수가 다음 날도 이어지는지 확인")
            elif chg < 0 and f < 0 and i > 0:
                pts.append(f"{m['name']}: 외국인이 팔고 개인이 받아 낸 하락 → 외국인 매도가 멈추는지 확인")
            elif chg < 0 and f > 0:
                pts.append(f"{m['name']}: 외국인은 샀는데 지수는 하락 → 기관·개인 매도가 더 컸음")
        if m["up"] is not None and m["down"] and m["up"] + m["down"] > 0:
            ratio = m["up"] / (m["up"] + m["down"])
            if chg > 0.5 and ratio < 0.45:
                pts.append(f"{m['name']}: 지수는 올랐는데 하락 종목이 더 많음 → 몇몇 대형주가 끌어올린 쏠림 장세")
            elif chg < -0.5 and ratio > 0.55:
                pts.append(f"{m['name']}: 지수는 내렸는데 상승 종목이 더 많음 → 대형주만 약한 장")
    s = tr.get("KOSPI")
    cross = crossed_ma20(s)
    if cross == "down":
        pts.append("코스피가 오늘 20일선 아래로 내려옴 → 단기 흐름이 꺾였는지 며칠 지켜보기")
    elif cross == "up":
        pts.append("코스피가 오늘 20일선 위로 회복")
    if s and s["gap20"] > 8:
        pts.append(f"코스피가 20일선보다 {s['gap20']:.0f}% 위 → 단기 과열 구간. 추격 매수는 정해 둔 규칙대로")
    if fx and fx["chg"] is not None and abs(fx["chg"]) >= 0.7:
        pts.append(f"원/달러 {pct(fx['chg'], 1)} 급변 → 외국인 수급에 영향, 다음 날 외국인 매매 확인")
    return pts + held_points(rows)


def us_points(tr, sectors, rows):
    pts = []
    vix = tr.get(".VIX")
    if vix:
        if vix["last"] >= 25:
            pts.append(f"VIX {vix['last']:.1f} (25 이상) → 공포가 큰 장. 하루 등락 폭이 커질 수 있음")
        elif vix["last"] <= 13:
            pts.append(f"VIX {vix['last']:.1f} (13 이하) → 시장이 매우 안심한 상태. 과열 여부 점검")
        if vix["chg"] is not None and vix["chg"] >= 15:
            pts.append(f"VIX 하루 {pct(vix['chg'], 0)} 급등 → 불안 심리 확산. 원인 뉴스 확인")
    tnx = tr.get("US10YT=RR")
    if tnx and abs(tnx["last"] - tnx["prev"]) >= 0.08:
        pts.append(f"미 10년물 금리 하루 {(tnx['last'] - tnx['prev']) * 100:+.0f}bp → 성장주(나스닥) 부담 여부 확인")
    on = [sectors[s]["chg"] for s in RISK_ON if sectors.get(s) and sectors[s]["chg"] is not None]
    off = [sectors[s]["chg"] for s in RISK_OFF if sectors.get(s) and sectors[s]["chg"] is not None]
    if on and off:
        diff = sum(on) / len(on) - sum(off) / len(off)
        if diff <= -1:
            pts.append(f"방어주(필수소비재·유틸리티·헬스케어)가 성장주보다 {abs(diff):.1f}%p 강함 → 위험 회피 분위기")
        elif diff >= 1:
            pts.append(f"성장주(기술·통신·경기소비재)가 방어주보다 {diff:.1f}%p 강함 → 위험 선호 분위기")
    sox = tr.get(".SOX")
    if sox and sox["chg"] is not None and abs(sox["chg"]) >= 2:
        pts.append(f"필라델피아 반도체 {pct(sox['chg'], 1)} → 오늘 국장 반도체(삼성전자·SK하이닉스) 출발에 영향")
    cross = crossed_ma20(tr.get(".INX"))
    if cross == "down":
        pts.append("S&P 500이 오늘 20일선 아래로 내려옴 → 단기 흐름 점검")
    elif cross == "up":
        pts.append("S&P 500이 오늘 20일선 위로 회복")
    return pts + held_points(rows)


def header(flag, title, d):
    return f"{flag} {title} · {d.strftime('%m/%d')}({WEEK[d.weekday()]})"


# ---------- 브리핑 ----------

def build_kr(force):
    today = datetime.now(KST)
    kospi, kosdaq = safe(naver.kr_market, "KOSPI"), safe(naver.kr_market, "KOSDAQ")
    if not force and (not kospi or kospi.get("date") != today.strftime("%Y%m%d")):
        print(f"오늘({today:%Y-%m-%d}) 국장 거래 기록이 없어 보내지 않습니다 "
              f"(마지막 거래일 {(kospi or {}).get('date')}).")
        return None
    tr = trends(["KOSPI", "KOSDAQ", "FX_USDKRW"])
    fx = tr.get("FX_USDKRW")
    rows = safe(stock_rows, "KOR") or []
    items = safe(news, "코스피 마감") or []

    parts = [header("🇰🇷", "국장 마감 브리핑", today)]
    idx = [f"{m['name']} {m['close']:,.2f} {arrow(m['chg'])}{pct(m['chg'])}"
           + (f" · 거래대금 {m['value']}" if m.get("value") else "") for m in (kospi, kosdaq) if m]
    if fx:
        idx.append(f"원/달러 {fx['last']:,.1f}원 ({pct(fx['chg'], 2)})")
    parts.append("📈 지수\n" + ("\n".join(idx) or "데이터 없음"))
    parts.append("📅 최근 흐름\n" + "\n".join([
        trend_line("코스피", tr.get("KOSPI"), (kospi or {}).get("high52")),
        trend_line("코스닥", tr.get("KOSDAQ"), (kosdaq or {}).get("high52"))]))

    crowd = []
    for m in (kospi, kosdaq):
        if not m:
            continue
        crowd.append(f"{m['name']} 순매수: 개인 {eok(m['individual'])} · 외국인 {eok(m['foreign'])} · 기관 {eok(m['organ'])}")
        if m["program"] is not None:
            crowd.append(f"  프로그램 {eok(m['program'])} (차익 {eok(m['programArb'])} / 비차익 {eok(m['programNonArb'])})")
        if m["up"] is not None and m["down"] is not None:
            tot = m["up"] + m["down"] + (m["flat"] or 0)
            crowd.append(f"  상승 {m['up']:.0f}(상한 {m['upper'] or 0:.0f}) · 하락 {m['down']:.0f}(하한 {m['lower'] or 0:.0f})"
                         f" · 보합 {m['flat'] or 0:.0f} → 오른 종목 {m['up'] / tot * 100:.0f}%")
    parts.append("👥 사람들의 동태 (누가 사고팔았나·종목 분위기)\n" + ("\n".join(crowd) or "데이터 없음"))
    day = (kospi or {}).get("date") or today.strftime("%Y%m%d")
    idx_chg = {m["code"]: {"chg": m["chg"]} for m in (kospi, kosdaq) if m}
    big = safe(movers.build, "kr", idx_chg, f"{day[:4]}-{day[4:6]}-{day[6:8]}")
    for sec in (big, stock_section(rows), news_section(items), checkpoint_section(kr_points([kospi, kosdaq], tr, fx, rows))):
        if sec:
            parts.append(sec)
    parts.append(site_links())
    parts.append("ℹ️ " + NOTE)
    return notify.Message(
        title="🇰🇷 국장 마감 브리핑", text="\n\n".join(parts), urgent=False,
        push_body=" · ".join(f"{m['name']} {pct(m['chg'], 1)} 외국인 {eok(m['foreign'])}" for m in (kospi, kosdaq) if m),
        data={"kind": "daily-kr", "at": int(today.timestamp()), "markets": [m for m in (kospi, kosdaq) if m],
              "trend": tr})


def build_us(force):
    now = datetime.now(KST)
    tr = trends(list(US_INDEX) + [".VIX", "US10YT=RR"])
    sp = tr.get(".INX")
    expect = datetime.now(NY).strftime("%Y-%m-%d")
    if not force and (not sp or sp["date"] != expect):
        print(f"뉴욕 {expect} 거래 기록이 없어 보내지 않습니다 (마지막 거래일 {(sp or {}).get('date')}).")
        return None
    sectors = trends(list(US_SECTORS))
    rows = safe(stock_rows, "US") or []
    items = safe(news, "뉴욕증시 마감", exclude=KR_MARKET_WORDS) or []

    parts = [header("🇺🇸", "미국장 마감 브리핑", now)]
    idx = [f"{name} {tr[c]['last']:,.2f} {arrow(tr[c]['chg'])}{pct(tr[c]['chg'])}"
           for c, name in US_INDEX.items() if tr.get(c)]
    parts.append("📈 지수\n" + ("\n".join(idx) or "데이터 없음"))
    parts.append("📅 최근 흐름\n" + "\n".join([trend_line("S&P 500", tr.get(".INX")),
                                             trend_line("나스닥", tr.get(".IXIC"))]))
    crowd = []
    if tr.get(".VIX"):
        v = tr[".VIX"]
        mood = ("평소보다 불안" if v["last"] > v["ma20"] * 1.1
                else "평소보다 안심" if v["last"] < v["ma20"] * 0.9 else "평소 수준")
        crowd.append(f"VIX(공포 지수) {v['last']:.2f} ({pct(v['chg'], 1)}) · 20일 평균 {v['ma20']:.1f} → {mood}")
    if tr.get("US10YT=RR"):
        t = tr["US10YT=RR"]
        crowd.append(f"미 10년물 금리 {t['last']:.2f}% (하루 {(t['last'] - t['prev']) * 100:+.0f}bp)")
    ranked = sorted([(s, v) for s, v in sectors.items() if v and v["chg"] is not None],
                    key=lambda x: x[1]["chg"], reverse=True)
    if ranked:
        crowd.append("돈이 몰린 섹터: " + ", ".join(f"{US_SECTORS[s]} {pct(v['chg'], 1)}" for s, v in ranked[:3]))
        crowd.append("돈이 빠진 섹터: " + ", ".join(f"{US_SECTORS[s]} {pct(v['chg'], 1)}" for s, v in ranked[-3:]))
    parts.append("👥 사람들의 동태 (심리·돈의 방향)\n" + ("\n".join(crowd) or "데이터 없음"))
    big = safe(movers.build, "us", {c: tr[c] for c in (".IXIC", ".INX") if tr.get(c)}, (sp or {}).get("date") or expect)
    for sec in (big, stock_section(rows), news_section(items), checkpoint_section(us_points(tr, sectors, rows))):
        if sec:
            parts.append(sec)
    parts.append(site_links())
    parts.append("ℹ️ " + NOTE)
    body = " · ".join(f"{US_INDEX[c]} {pct(tr[c]['chg'], 1)}" for c in (".IXIC", ".INX") if tr.get(c))
    if tr.get(".VIX"):
        body += f" · VIX {tr['.VIX']['last']:.1f}"
    return notify.Message(title="🇺🇸 미국장 마감 브리핑", text="\n\n".join(parts), urgent=False, push_body=body,
                          data={"kind": "daily-us", "at": int(now.timestamp()), "trend": tr})


def main(argv=None):
    ap = argparse.ArgumentParser(description="장 마감 브리핑")
    ap.add_argument("market", choices=["kr", "us"])
    ap.add_argument("--dry-run", action="store_true", help="보내지 않고 화면에 찍는다")
    ap.add_argument("--force", action="store_true", help="휴장일이어도 마지막 거래일 기준으로 만든다")
    args = ap.parse_args(argv)

    msg = build_kr(args.force) if args.market == "kr" else build_us(args.force)
    if msg is None:
        return 0
    channels = [notify.Console()] if args.dry_run else (notify.from_env() or [notify.Console()])
    if not args.dry_run and not notify.from_env():
        notify.explain_missing()
    bad = notify.send_all(channels, msg)
    print(f"보냄 → {', '.join(c.name for c in channels)}" + (f" (실패: {', '.join(bad)})" if bad else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
