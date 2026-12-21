"""오늘 크게 움직인 종목과 그 이유 (장 마감 브리핑의 한 칸).

관심 종목만이 아니라 시장 전체에서 많이 오르내린 종목을 골라, 왜 움직였는지 붙인다.
잡주는 빼려고 처음부터 시가총액 순위 목록에서만 고른다.

고르는 법 (기준값은 아래 RULES에서 바꾼다)
  · 국장: 코스피·코스닥 시총 순위에서 시총 1조 원 이상, 오늘 거래대금 100억 원 이상
  · 미장: 나스닥·뉴욕거래소 시총 순위에서 시총 100억 달러 이상, 오늘 거래대금 1억 달러 이상
  · 둘 다: 보통주만 (ETF·우선주·스팩 제외), 거래정지 제외, 오늘 거래 기록이 있는 종목만
  · 하루 등락이 ±4% 이상인 종목을 오른 쪽·내린 쪽 최대 5개씩
    기준을 넘은 종목이 없으면 가장 많이 움직인 3개를 보여 주고 그렇다고 적는다

이유 붙이는 법
  · 뉴스: 오늘 기사 중 '왜'를 담은 제목 하나. 국내는 네이버 종목 뉴스 + 구글 뉴스 RSS, 미국은 구글 뉴스 RSS
    (한국어가 없으면 영어, 티커로 검색). 등락 표현·이유 단어가 있으면 점수를 주고,
    '주가 ○○원 상승 마감' 같은 시세 보도와 옵션 시세 페이지는 뺀다. 마땅한 기사가 없으면 없다고 적는다
  · 숫자: 지수·동종업종과 비교한 요인 짐작 (run.py factor_hint와 같은 1.5%p 규칙)
    동종업종은 국내는 네이버 동종업종 비교 종목, 미국은 시총 순위 목록 안 같은 업종 종목의 평균
  뉴스 제목은 기사에서 가져온 것이고, 요인은 숫자로 짐작한 것이다. 확인은 직접 한다.

확인: python alerts/movers.py kr   (또는 us) 고른 종목과 이유를 화면에 찍는다
"""
import html
import re
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import naver  # noqa: E402
import stock  # noqa: E402

KST = ZoneInfo("Asia/Seoul")
NY = ZoneInfo("America/New_York")

RULES = {
    "kr": {"markets": ("KOSPI", "KOSDAQ"), "min_cap": 1e12, "min_value": 1e10, "move": 4.0,
           "cap_label": "시총 1조 원", "value_label": "거래대금 100억 원"},
    "us": {"markets": ("NASDAQ", "NYSE"), "min_cap": 1e10, "min_value": 1e8, "move": 4.0,
           "cap_label": "시총 100억 달러", "value_label": "거래대금 1억 달러"},
}
PER_SIDE = 5            # 오른 쪽·내린 쪽 최대 개수
FALLBACK_N = 3          # 기준을 넘은 종목이 없을 때 보여 줄 개수
MAX_PAGES = 8           # 시총 순위를 몇 쪽(100개씩)까지 넘길지
MARKET_KO = {"KOSPI": "코스피", "KOSDAQ": "코스닥", "NASDAQ": "나스닥", "NYSE": "뉴욕"}

PREFERRED_RE = re.compile(r"\d?우[A-C]?$|\(전환\)$")
SPAC_WORDS = ("스팩", "기업인수목적")


# ---------- 후보 목록 ----------

def _rank_url(market, page):
    if market in ("KOSPI", "KOSDAQ"):
        return f"https://m.stock.naver.com/api/stocks/marketValue/{market}?page={page}&pageSize=100"
    return f"https://api.stock.naver.com/stock/exchange/{market}/marketValue?page={page}&pageSize=100"


def parse_row(x, market):
    """네이버 시총 순위 한 줄 → 우리 형식. 시총·거래대금은 원(국내) 또는 달러(미국) 단위 숫자."""
    kr = market in ("KOSPI", "KOSDAQ")
    if kr:
        cap = naver.num(x.get("marketValueRaw"))
        value = naver.num(x.get("accumulatedTradingValueRaw"))
    else:
        cap = naver.num(x.get("marketValue"))
        cap = cap * 1000 if cap is not None else None          # 미국 시총은 천 달러 단위로 온다
        eok = stock.amount_eok(x.get("accumulatedTradingValue"))  # '492억 USD' → 492
        value = eok * 1e8 if eok is not None else None
    stop = (x.get("tradeStopType") or {}).get("name")
    return {
        "code": x.get("itemCode") if kr else x.get("reutersCode"),
        "symbol": x.get("itemCode") if kr else x.get("symbolCode"),
        "name": x.get("stockName") or "", "nameEng": x.get("stockNameEng"),
        "market": market, "kind": x.get("stockEndType"), "halted": bool(stop and stop != "TRADING"),
        "price": naver.num(x.get("closePrice")), "chg": naver.signed_ratio(x),
        "cap": cap, "value": value, "date": str(x.get("localTradedAt") or "")[:10],
        "industry": (x.get("industryCodeType") or {}).get("industryGroupKor"),
        "currency": "KRW" if kr else "USD",
    }


def fetch_market(market, min_cap):
    """시총 순위를 min_cap 아래로 내려갈 때까지 받는다."""
    out = []
    for page in range(1, MAX_PAGES + 1):
        rows = naver.get(_rank_url(market, page)).get("stocks") or []
        out += [parse_row(x, market) for x in rows]
        if len(rows) < 100 or (out[-1]["cap"] or 0) < min_cap:
            break
    return out


def universe(nation):
    rule = RULES[nation]
    with ThreadPoolExecutor(max_workers=2) as pool:
        lists = list(pool.map(lambda m: fetch_market(m, rule["min_cap"]), rule["markets"]))
    return [r for rows in lists for r in rows]


# ---------- 고르기 (네트워크 없음, test_movers.py) ----------

def is_junk(r, rule, day):
    """빼는 종목이면 이유 한 마디, 아니면 None."""
    if r["kind"] != "stock":
        return "ETF 등"
    if r["market"] in ("KOSPI", "KOSDAQ") and PREFERRED_RE.search(r["name"]):
        return "우선주"
    if any(w in r["name"] for w in SPAC_WORDS):
        return "스팩"
    if r["halted"]:
        return "거래정지"
    if r["date"] != day:
        return "오늘 거래 없음"
    if r["chg"] is None or r["price"] is None:
        return "시세 없음"
    if (r["cap"] or 0) < rule["min_cap"]:
        return "시총 미달"
    if (r["value"] or 0) < rule["min_value"]:
        return "거래대금 미달"
    return None


def pick(rows, nation, day):
    """(고른 종목 목록, 기준을 넘은 종목이 있었는지). 오른 종목(많이 오른 순) 다음에 내린 종목(많이 내린 순)."""
    rule = RULES[nation]
    seen, ok = set(), []
    for r in rows:
        if r["code"] in seen or is_junk(r, rule, day):
            continue
        seen.add(r["code"])
        ok.append(r)
    ups = sorted([r for r in ok if r["chg"] >= rule["move"]], key=lambda r: -r["chg"])[:PER_SIDE]
    downs = sorted([r for r in ok if r["chg"] <= -rule["move"]], key=lambda r: r["chg"])[:PER_SIDE]
    if ups or downs:
        return ups + downs, True
    top = sorted(ok, key=lambda r: -abs(r["chg"]))[:FALLBACK_N]
    return sorted(top, key=lambda r: -r["chg"]), False


# ---------- 이유: 뉴스 ----------

UP_WORDS = ("급등", "상승", "강세", "껑충", "불기둥", "훨훨", "상한가", "신고가", "최고가", "반등", "↑", "랠리",
            "날개", "치솟", "뛰", "올라", "surge", "soar", "jump", "rally", "climb", "gain", "rise", "up ")
DOWN_WORDS = ("급락", "하락", "약세", "추락", "폭락", "하한가", "신저가", "↓", "곤두박질", "털썩", "미끄러", "내려",
              "빠져", "plunge", "tumble", "sink", "slump", "drop", "fall", "slide", "down ")
WHY_WORDS = ("실적", "어닝", "가이던스", "수주", "계약", "인수", "합병", "편입", "승인", "임상", "목표가", "규제",
             "기대", "우려", "호재", "악재", "발표", "출시", "공개", "수혜", "타격", "부진", "호조", "경고", "영향",
             "기술이전", "소송", "제재", "덕분", "때문", "관련주", "테마", "정책", "수출", "매출", "이익",
             "earnings", "guidance", "deal", "acquire", "upgrade", "downgrade", "approval", "outlook",
             " after ", " amid ", " on ", " as ", "why ")
SKIP_WORDS = ("결산", "추천", "시그널", "리딩방", "무료", "특징주 모음")
SKIP_RE = re.compile(r"\b(call|put) \(|Stock Price, News, Quote|Interactive Stock Chart|Stock Price Today", re.I)
PRICE_ONLY_RE = re.compile(r"\d[\d,]*\s*원|\d+(\.\d+)?\s*%")
MIN_SCORE = 3           # 이보다 낮으면 '이유가 담긴 기사 없음'으로 본다
NAME_SUFFIX = (" 홀딩스", " 홀딩", " 테크놀로지스", " 테크놀로지", " 코퍼레이션", " 인코퍼레이티드", " 인터내셔널",
               " 컴퍼니", " 그룹", " ADR", " 클래스 A", " 클래스 C", " Inc", " Corp")


def short_name(name):
    """'크레도 테크놀로지 그룹 홀딩' → '크레도'. 뒤에 붙는 회사 형태 말을 떼어 기사 제목과 맞춘다."""
    s, changed = name.strip(), True
    while changed:
        changed = False
        for suf in NAME_SUFFIX:
            if s.endswith(suf):
                s, changed = s[: -len(suf)].strip(), True
    return s


def _name_re(name):
    """제목에서 종목명을 찾는 패턴. 공백은 있어도 없어도 되고, 앞에 한글이 붙은 다른 이름(하나마이크론)은 거른다."""
    parts = [re.escape(p) for p in name.split()]
    return re.compile(r"(?<![가-힣A-Za-z])" + r"\s*".join(parts), re.I)


def score_title(title, names, up, tagged=False):
    """제목 점수 (높을수록 '왜 움직였나'를 담은 기사). 쓸 수 없는 제목이면 None.
    tagged: 네이버가 그 종목 뉴스로 묶은 기사라 제목에 종목명이 없어도 후보로 본다 (예: '현대차그룹주 일제히 강세')."""
    named = any(_name_re(n).search(title) for n in names if n)
    if not named and not tagged:
        return None
    low = f" {title.lower()} "
    if any(w.lower() in low for w in SKIP_WORDS) or SKIP_RE.search(title):
        return None
    same = UP_WORDS if up else DOWN_WORDS
    has_move = any(w in low for w in same)
    has_why = any(w in low for w in WHY_WORDS)
    if not named and not has_move:
        return None                      # 종목명도 등락 표현도 없는 시장 기사
    s = (3 if has_move else 0) + (3 if has_why else 0) + (1 if named else -1)
    if PRICE_ONLY_RE.search(title) and not has_why:
        s -= 2                           # '주가 57,000원 상승 마감' 같은 시세 보도
    return s


def rss_titles(query, lang="ko"):
    loc = "hl=ko&gl=KR&ceid=KR:ko" if lang == "ko" else "hl=en-US&gl=US&ceid=US:en"
    url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(f"{query} when:1d") + "&" + loc
    req = urllib.request.Request(url, headers={"User-Agent": naver.HEADERS["User-Agent"]})
    with urllib.request.urlopen(req, timeout=12) as r:
        xml = r.read().decode("utf-8", "replace")
    out = []
    for item in re.findall(r"<item>(.*?)</item>", xml, re.S)[:20]:
        title = html.unescape((re.search(r"<title>(.*?)</title>", item, re.S) or [None, ""])[1]).strip()
        src = html.unescape((re.search(r"<source[^>]*>(.*?)</source>", item, re.S) or [None, ""])[1]).strip()
        if src and title.endswith(f" - {src}"):
            title = title[: -len(src) - 3]
        out.append({"title": title, "source": src})
    return out


def naver_titles(code, day):
    """네이버가 그 국내 종목 뉴스로 묶은 오늘 기사."""
    groups = naver.get(f"https://m.stock.naver.com/api/news/stock/{code}?pageSize=20&page=1")
    ymd = day.replace("-", "")
    return [{"title": html.unescape(it.get("titleFull") or it.get("title") or ""), "source": it.get("officeName"),
             "tagged": True}
            for g in groups for it in g.get("items") or [] if str(it.get("datetime", "")).startswith(ymd)]


def best_headline(items, names, up):
    best, best_s = None, MIN_SCORE - 1
    for it in items:
        s = score_title(it["title"], names, up, it.get("tagged", False))
        if s is not None and s > best_s:
            best, best_s = it, s
    return best


def headline(r, day):
    """그 종목의 오늘 기사 중 이유를 담은 제목 하나 (없으면 None).
    한국어: 네이버 종목 뉴스(국내만) + 구글 뉴스 '이름 주가' → 없으면 '이름'만으로 다시
    미국 종목은 그래도 없으면 영어 기사(티커)."""
    up = r["chg"] > 0
    name = short_name(r["name"])
    names = [r["name"], name] + ([r["symbol"]] if r["currency"] == "USD" and r.get("symbol") else [])
    items = (run_safe(naver_titles, r["code"], day) or []) if r["currency"] == "KRW" else []
    items += run_safe(rss_titles, f"{name} 주가") or []
    h = best_headline(items, names, up) or best_headline(run_safe(rss_titles, name) or [], names, up)
    if h or r["currency"] != "USD":
        return h
    eng = short_name((r.get("nameEng") or "").split(",")[0])
    return best_headline(run_safe(rss_titles, f"{r['symbol']} stock", "en") or [], [r["symbol"], eng], up)


def run_safe(fn, *a):
    try:
        return fn(*a)
    except Exception as e:
        print(f"[건너뜀] {fn.__name__} {a}: {type(e).__name__} {e}")
        return None


# ---------- 이유: 숫자 ----------

INDEX_OF = {"KOSPI": ("KOSPI", "코스피"), "KOSDAQ": ("KOSDAQ", "코스닥"),
            "NASDAQ": (".IXIC", "나스닥"), "NYSE": (".INX", "S&P 500")}


def peer_avg_from_list(r, rows):
    """미국: 시총 순위 목록 안 같은 업종(네이버 업종 분류) 종목의 평균 등락. 3개 미만이면 None."""
    if not r.get("industry"):
        return None
    xs = [x["chg"] for x in rows if x.get("industry") == r["industry"] and x["code"] != r["code"]
          and x["chg"] is not None]
    return sum(xs) / len(xs) if len(xs) >= 3 else None


def peer_avg_from_detail(code):
    """국내: 네이버 동종업종 비교 종목의 평균 등락."""
    d = run_safe(stock.detail, code)
    xs = [p["changePct"] for p in (d or {}).get("peers") or [] if p.get("changePct") is not None]
    return sum(xs) / len(xs) if xs else None


def numbers_hint(chg, ich, iname, pavg):
    """지수·동종업종과 비교해 어디서 온 움직임인지 짐작한다 (run.py factor_hint와 같은 1.5%p 규칙)."""
    if ich is not None and abs(chg - ich) < 1.5:
        why = "시장 전체 흐름을 따라감"
    elif pavg is not None and abs(chg - pavg) < 1.5:
        why = "업종 공통 요인"
    else:
        why = "종목 고유 요인 가능성"
    bits = [why]
    if ich is not None:
        bits.append(f"{iname} {ich:+.1f}%, 시장 대비 {chg - ich:+.1f}%p")
    if pavg is not None:
        bits.append(f"동종업종 평균 {pavg:+.1f}%")
    return " · ".join(bits)


def explain(picks, rows, indices, day):
    """고른 종목마다 뉴스 제목과 숫자 요인을 붙인다. indices: 지수 기호 → {'chg': ...}."""
    def one(r):
        sym, iname = INDEX_OF[r["market"]]
        ich = (indices.get(sym) or {}).get("chg")
        pavg = peer_avg_from_detail(r["code"]) if r["currency"] == "KRW" else peer_avg_from_list(r, rows)
        return dict(r, news=headline(r, day), hint=numbers_hint(r["chg"], ich, iname, pavg))
    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(one, picks))


# ---------- 문장 ----------

def cap_text(r):
    if r["currency"] == "KRW":
        v = r["cap"] / 1e12
        return f"{v:,.0f}조" if v >= 10 else f"{v:.1f}조"
    v = r["cap"] / 1e8                         # 억 달러
    return f"{v / 10000:.1f}조 달러" if v >= 10000 else f"{v:,.0f}억 달러"


def section(nation, rows, met):
    rule = RULES[nation]
    title = (f"🔥 오늘 크게 움직인 종목 (±{rule['move']:.0f}% 이상 · {rule['cap_label']}↑ · "
             f"{rule['value_label']}↑, ETF·우선주·스팩 제외)")
    if not rows:
        return title + "\n데이터 없음"
    lines = [title]
    if not met:
        lines.append(f"기준(±{rule['move']:.0f}%)을 넘은 종목이 없어 가장 많이 움직인 {len(rows)}개")
    prev_news = None
    for r in rows:
        mark = "🔺" if r["chg"] > 0 else "🔻"
        sector = f" · {r['industry']}" if r.get("industry") else ""
        lines.append(f"{mark} {r['name']} {r['chg']:+.1f}% ({MARKET_KO[r['market']]} · 시총 {cap_text(r)}{sector})")
        n = r.get("news")
        if n and n["title"] == prev_news:
            lines.append("   └ 뉴스: 위와 같은 기사")
        elif n:
            lines.append(f"   └ 뉴스: {n['title']}" + (f" ({n['source']})" if n.get("source") else ""))
        else:
            lines.append("   └ 뉴스: 이유가 담긴 오늘 기사를 찾지 못함 (공시·실적 일정 확인)")
        prev_news = n["title"] if n else None
        if r.get("hint"):
            lines.append(f"   └ 숫자: {r['hint']}")
    lines.append("뉴스는 기사 제목을 옮긴 것이고, '숫자'는 지수·업종과 비교해 짐작한 것입니다.")
    return "\n".join(lines)


def build(nation, indices, day):
    """브리핑에 넣을 칸 하나. day는 그 시장의 거래일(YYYY-MM-DD). indices는 run.INDEX 기호 → {'chg': ...}."""
    rows = universe(nation)
    picks, met = pick(rows, nation, day)
    return section(nation, explain(picks, rows, indices, day), met)


def main(argv=None):
    nation = (argv or sys.argv[1:] or ["kr"])[0]
    if nation == "kr":
        day = datetime.now(KST).strftime("%Y-%m-%d")
        idx = {c: {"chg": (run_safe(naver.now, c) or {}).get("chg")} for c in ("KOSPI", "KOSDAQ")}
    else:
        sp = naver.trend(".INX")
        day = sp["date"]
        idx = {c: {"chg": (run_safe(naver.trend, c) or {}).get("chg")} for c in (".IXIC", ".INX")}
    print(build(nation, idx, day))
    return 0


if __name__ == "__main__":
    sys.exit(main())
