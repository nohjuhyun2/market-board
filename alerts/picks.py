"""볼 만한 종목 고르기 (사이트 첫 화면과 성적 기록이 같이 쓴다).

급등주가 아니라 오래 들고 갈 후보를 좁히는 용도다. 오를 종목을 맞히는 규칙이 아니고, 매매 권유가 아니다.
맞는 종목이 없으면 빈 목록을 돌려준다 (억지로 채우지 않는다).

과거 시험 (2026-12-29, research/picks_backtest.py, 수급 규칙 2~4만, 상위 5개, 다음 날 종가 매수, 2024-10-29~2026-12):
20거래일 뒤 평균이 코스피와 비교해 앞쪽 기간 +0.1%p, 뒤쪽 기간(2025-11-14부터) -3.2%p였다. 기간·추세를 바꾼 규칙 8개도
두 기간 모두 코스피와 같은 종목군 평균을 함께 이긴 것이 없었다. 그래서 수급 규칙의 숫자를 더 맞추지 않고, 사이트에도 그렇게 적는다.
PER·이익 규칙(5)은 과거 추정치를 구할 수 없어 시험하지 못했다. 고른 이유와 어긋나는 종목을 빼는 상식 규칙이다.

기준일은 투자자별 매매가 나온 마지막 거래일이다. 장중에는 어제가 기준이라 하루 동안 목록이 바뀌지 않는다.

고르는 법 (기준값은 아래 RULES)
  1. 보통주이고 시총 1조 원 이상, 최근 5일 평균 거래대금 100억 원 이상
  2. 최근 5일 동안 외국인도 기관도 합계로 샀고, 각자 3일 이상 샀다
  3. 둘이 산 양이 5일 거래량의 3% 이상 (스쳐 간 매수 빼기)
  4. 기준일에 5% 넘게 오르거나 5일 동안 10% 넘게 오른 종목은 뺀다 (추격 매수 피하기)
  5. 최근 1년 이익과 올해 추정 이익이 모두 흑자, 올해 추정이 최근 1년보다 10% 넘게 줄지 않음, PER 5~25배
     (5배 아래는 한 번뿐인 이익이거나 이익이 꺾이기 직전일 때가 많아 뺀다)
  6. 산 양의 비율이 높은 순서로, 같은 업종은 2개까지, 모두 5개까지

확인: python alerts/picks.py
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bands  # noqa: E402
import movers  # noqa: E402
import naver  # noqa: E402
import stock  # noqa: E402

RULES = {"min_cap": 1e12, "min_value": 1e10, "days": 5, "buy_days": 3, "min_strength": 3.0,
         "max_day": 5.0, "max_run": 10.0, "min_per": 5.0, "max_per": 25.0, "min_growth": 0.9, "per_industry": 2, "limit": 5}
WORKERS = 12


# ---------- 데이터 ----------

def candidates():
    """코스피·코스닥 시총 1조 원 이상 보통주. 거래대금은 장 초반에 작게 나와서 여기서 거르지 않는다."""
    out, seen = [], set()
    for r in movers.universe("kr"):
        if (r["code"] in seen or r["kind"] != "stock" or r["halted"] or (r["cap"] or 0) < RULES["min_cap"]
                or movers.PREFERRED_RE.search(r["name"]) or any(w in r["name"] for w in movers.SPAC_WORDS)):
            continue
        seen.add(r["code"])
        out.append(r)
    return out


def flow_rows(code, n=20):
    """일별 투자자 매매, 최근 날짜가 앞. [{'date','close','foreign','organ','volume'}]"""
    rows = naver.get(f"https://m.stock.naver.com/api/stock/{code}/trend?pageSize={n}")
    out = []
    for r in rows:
        x = {"date": str(r.get("bizdate") or ""), "close": naver.num(r.get("closePrice")),
             "foreign": naver.num(r.get("foreignerPureBuyQuant")), "organ": naver.num(r.get("organPureBuyQuant")),
             "volume": naver.num(r.get("accumulatedTradingVolume"))}
        if x["date"] and None not in x.values():
            out.append(x)
    return out


# ---------- 규칙 (네트워크 없음, test_picks.py) ----------

def streak(values):
    """맨 앞(최근)부터 며칠 연속 순매수인지."""
    k = 0
    while k < len(values) and values[k] > 0:
        k += 1
    return k


def flow_signal(rows):
    """수급 규칙(1의 거래대금, 2, 3, 4)을 통과하면 요약, 아니면 None. rows는 기준일이 맨 앞."""
    n = RULES["days"]
    if len(rows) < n + 1:
        return None
    last = rows[:n]
    vol = sum(r["volume"] for r in last)
    if vol <= 0 or any(r["close"] <= 0 for r in rows[:n + 1]):
        return None
    f, o = [r["foreign"] for r in last], [r["organ"] for r in last]
    day = (rows[0]["close"] / rows[1]["close"] - 1) * 100
    run = (rows[0]["close"] / rows[n]["close"] - 1) * 100
    strength = (sum(f) + sum(o)) / vol * 100
    ok = (sum(r["volume"] * r["close"] for r in last) / n >= RULES["min_value"]
          and sum(f) > 0 and sum(o) > 0
          and sum(v > 0 for v in f) >= RULES["buy_days"] and sum(v > 0 for v in o) >= RULES["buy_days"]
          and strength >= RULES["min_strength"] and day < RULES["max_day"] and run < RULES["max_run"])
    if not ok:
        return None
    closes = [r["close"] for r in rows[:20]]
    return {"date": rows[0]["date"], "close": rows[0]["close"], "day": day, "run": run, "strength": strength,
            "foreignDays": sum(v > 0 for v in f), "organDays": sum(v > 0 for v in o),
            "foreignStreak": streak([r["foreign"] for r in rows]), "organStreak": streak([r["organ"] for r in rows]),
            "amount": sum((r["foreign"] + r["organ"]) * r["close"] for r in last) / 1e8,   # 억원, 종가로 어림
            "gap20": (closes[0] / (sum(closes) / len(closes)) - 1) * 100 if len(closes) >= 20 else None}


def value_signal(close, d):
    """이익·가격 규칙(5). d는 stock.detail 응답. 통과하면 {'per','forward'}, 아니면 None."""
    eps, cns = d.get("eps"), d.get("cnsEps")
    if not eps or eps <= 0 or (cns is not None and cns < eps * RULES["min_growth"]):
        return None
    per = close / (cns or eps)
    return {"per": per, "forward": bool(cns)} if RULES["min_per"] <= per <= RULES["max_per"] else None


def choose(rows):
    """산 양의 비율이 높은 순서로, 같은 업종은 per_industry개까지."""
    out, count = [], {}
    for r in sorted(rows, key=lambda r: -r["strength"]):
        k = r.get("industry")
        if k and count.get(k, 0) >= RULES["per_industry"]:
            continue
        count[k] = count.get(k, 0) + 1
        out.append(r)
        if len(out) >= RULES["limit"]:
            break
    return out


def won_eok(v):
    return f"{v / 10000:.1f}조 원" if v >= 10000 else f"{v:,.0f}억 원"


def reasons(s, v, d):
    def who(name, k, days):
        return f"{name} {k}일 연속" if k >= 3 else f"{name} 5일 중 {days}일"
    out = [f"{who('외국인', s['foreignStreak'], s['foreignDays'])}, {who('기관', s['organStreak'], s['organDays'])} 순매수",
           f"5일 동안 둘이 약 {won_eok(s['amount'])}어치 매수 (거래량의 {s['strength']:.0f}%)"]
    out.append(f"{'올해 예상' if v['forward'] else '최근 1년'} 이익 기준 PER {v['per']:.1f}배"
               + (f", 배당 {d['dividendYield']:.1f}%" if (d.get("dividendYield") or 0) >= 2 else ""))
    return out


def cautions(s, v, d, zone=None):
    """조심할 점. 중요한 것부터 2개까지. 걸리는 게 없으면 그렇다고 적는다."""
    out, cns = [], d.get("cnsEps")
    if s["day"] <= -4:
        out.append(f"기준일에 {abs(s['day']):.1f}% 하락. 나쁜 소식이 있었는지 뉴스 확인")
    if zone and zone["id"] in ("in_hi", "above_hi"):
        out.append("정해 둔 적정 가격 밴드의 위쪽이라 비싼 구간")
    if s["gap20"] is not None and s["gap20"] < 0:
        out.append(f"아직 20일 평균 가격보다 {abs(s['gap20']):.1f}% 아래")
    if d.get("high52") and s["close"] >= d["high52"] * 0.95:
        out.append("1년 최고가 근처라 떨어질 폭도 큼")
    if not cns:
        out.append("증권사 이익 예상치가 없어 지난 이익으로만 계산")
    if v["per"] > 18:
        out.append(f"PER {v['per']:.0f}배로 싼 편은 아님")
    if (d.get("pbr") or 0) > 3:
        out.append(f"자산 대비 가격(PBR {d['pbr']:.1f}배)이 높은 편")
    return out[:2] or ["숫자로 걸리는 점은 없음. 최근 실적과 공시는 직접 확인"]


# ---------- 모으기 ----------

def build():
    """{'date': 기준일(YYYY-MM-DD), 'checked': 살펴본 종목 수, 'picks': [...]}"""
    base = candidates()
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        flows = list(pool.map(lambda r: movers.run_safe(flow_rows, r["code"]) or [], base))
    got = [(r, f) for r, f in zip(base, flows) if f]
    if len(got) < len(base) * 0.8:
        raise RuntimeError(f"수급 데이터를 {len(got)}/{len(base)}개만 받음")
    day = max(f[0]["date"] for _, f in got)
    hits = [(r, s) for r, f in got if f[0]["date"] == day for s in [flow_signal(f)] if s]

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        details = list(pool.map(lambda h: movers.run_safe(stock.detail, h[0]["code"]), hits))
    cfg, rows = bands.load(), []
    for (r, s), d in zip(hits, details):
        v = value_signal(s["close"], d) if d else None
        if not v:
            continue
        rule = cfg["stocks"].get(r["code"])
        band = bands.calc(rule, d) if rule else None
        zone = cfg["zones"][bands.rank(band, s["close"])] if band else None
        report = (d.get("reports") or [None])[0]
        rows.append({"code": r["code"], "name": r["name"], "market": movers.MARKET_KO[r["market"]],
                     "industry": d.get("industry"), "cap": movers.cap_text(r), "close": s["close"],
                     "day": s["day"], "strength": s["strength"], "reasons": reasons(s, v, d),
                     "cautions": cautions(s, v, d, zone), "zone": zone["label"] if zone else None,
                     "report": report})
    return {"date": f"{day[:4]}-{day[4:6]}-{day[6:]}", "checked": len(got), "flowHits": len(hits), "picks": choose(rows)}


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=1))
