"""1시간마다 도는 대응 전략 알림.

하는 일
  1. 종목 시세·지표(네이버)를 받는다. 1시간 변화는 국내는 네이버 1분봉, 미국은 직전 실행 때 저장한 가격과 비교한다.
     (미국 분봉은 네이버에 없다. 직전 가격은 state/last.json, 버셀에서는 /tmp라 실행 사이에 사라질 수 있다.)
  2. bands.json 규칙으로 밴드·구간·투자 의견을 계산하고, 1시간 전 가격과 비교한다.
  3. 긴급 / 주의 / 그 밖으로 나눠 리포트를 만들고, 긴급이 있으면 소리 나는 알림을 따로 먼저 보낸다.
  4. 급하게 움직인 종목은 지수·동종업종과 비교해 변동 요인을 짐작해 붙인다.

긴급 기준 (bands.json의 alerts에서 바꾼다)
  · 지난 1시간 사이 하한·상향 밴드에 들어가거나 밴드 밖으로 나감
  · 1시간 등락 ±3% 이상, 또는 하루 등락 ±6% 이상
    하루 급변은 직전 시간대(정시~정시) 내내 이미 기준을 넘어 있었으면 직전 실행이 알렸다고 보고
    주의(⚠️ '하루 +7.0% 유지')로 내린다. 같은 종목에 소리 알림이 매시간 반복되지 않게 하려는 것.
    버셀 무료 예약은 실행 시각이 시간대 안에서 들쭉날쭉해서, '내내 넘어 있었을 때'만 중복으로 본다 (놓치는 것보다 한 번 더 울리는 쪽).
주의 기준: 밴드 경계까지 2% 안쪽, 밴드 밖에 머무는 중, 밴드에서 사이 구간으로 돌아옴

실행
  python alerts/run.py              장이 열린 종목이 있을 때만 보낸다 (채널은 notify.py 환경변수)
  python alerts/run.py --dry-run    보내지 않고 화면에 찍는다
  python alerts/run.py --force      장이 닫혀 있어도 전 종목으로 만든다 (확인용)
시세는 비공식 경로(네이버)라 막히거나 지연될 수 있다. 봇 차단을 우회하는 방법은 쓰지 않는다.
보유 종목은 holdings.json에 적는다. 보유 종목은 📌 표시와 함께 리포트 맨 앞에 온다.
"""
import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bands  # noqa: E402
import naver  # noqa: E402
import notify  # noqa: E402
import stock  # noqa: E402

KST = ZoneInfo("Asia/Seoul")
INDEX = {"KOSPI": ("KOSPI", "코스피"), "KOSDAQ": ("KOSDAQ", "코스닥"),
         "NASDAQ": (".IXIC", "나스닥"), "US": (".INX", "S&P 500")}
HERE = Path(__file__).resolve().parent
# 버셀 함수는 /tmp만 쓸 수 있다. 1시간 리포트는 국장 시간에만 돌아서 미국 종목 비교값은 지금 쓰이지 않으니,
# 실행 사이에 사라져도 괜찮은 /tmp에 둔다.
STATE_PATH = (Path("/tmp/alert-state") if os.environ.get("VERCEL") else HERE / "state") / "last.json"
HOLDINGS_PATH = HERE / "holdings.json"


# ---------- 데이터 ----------

def load_holdings():
    try:
        return set(str(c) for c in json.loads(HOLDINGS_PATH.read_text(encoding="utf-8")).get("codes") or [])
    except FileNotFoundError:
        return set()


def load_state():
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def save_state(details, now_ts):
    STATE_PATH.parent.mkdir(exist_ok=True)
    prev = load_state()
    for c, d in details.items():
        if d.get("price") and not d.get("error"):
            prev[c] = {"t": now_ts, "p": d["price"]}
    STATE_PATH.write_text(json.dumps(prev, ensure_ascii=False), encoding="utf-8")


def fetch_all(codes):
    """종목 상세(네이버), 지수 지금 값, 국내 종목의 오늘 1분봉."""
    def safe_detail(c):
        try:
            return stock.detail(c)
        except Exception as e:
            return {"code": c, "error": str(e)}

    def safe_now(c):
        try:
            return naver.now(c)
        except Exception as e:
            return {"error": str(e)}

    def safe_minutes(c):
        try:
            return naver.kr_minutes(c)
        except Exception:
            return []
    kr = [c for c in codes if c.isdigit()]
    with ThreadPoolExecutor(max_workers=6) as pool:
        details = dict(zip(codes, pool.map(safe_detail, codes)))
        indices = dict(zip([s for s, _ in INDEX.values()], pool.map(safe_now, [s for s, _ in INDEX.values()])))
        minutes = dict(zip(kr, pool.map(safe_minutes, kr)))
    return details, indices, minutes


def index_of(d):
    if d.get("nation") == "KOR":
        return INDEX["KOSDAQ"] if "KOSDAQ" in (d.get("exchange") or "").upper() else INDEX["KOSPI"]
    return INDEX["NASDAQ"] if str(d.get("code", "")).endswith(".O") else INDEX["US"]


def hour_window(code, minutes, state, now_ts):
    """(지금 가격, 비교 가격, 비교 이름).
    국내: 네이버 1분봉에서 마지막 봉과 그 1시간 전 봉. 장 시작 1시간이 안 됐으면 첫 봉과 비교한다.
    미국: 직전 실행 때 저장한 가격 (40~100분 전 값만 쓴다. 너무 가깝거나 멀면 비교하지 않는다)."""
    pts = minutes.get(code) or []
    if len(pts) >= 2:
        last = pts[-1]
        before = [p for p in pts if p["t"] <= last["t"] - 3600]
        ref = before[-1] if before else pts[0]
        return last["c"], ref["c"], ("1시간" if before else "장 시작")
    prev = state.get(code)
    if prev and 40 * 60 <= now_ts - prev["t"] <= 100 * 60:
        return None, prev["p"], f"{round((now_ts - prev['t']) / 60)}분"
    return None, None, None


def day_move_already_alerted(code, minutes, price, chg_day, threshold, now_ts):
    """하루 급변이 직전 시간대(정시~정시) 내내 기준을 넘어 있었는지 (국내 1분봉으로 본다).
    그랬다면 직전 실행이 그 시간대 어느 때 돌았든 이미 긴급으로 알렸다."""
    pts = minutes.get(code) or []
    if not pts or chg_day in (None, -100):
        return False
    prev_close = price / (1 + chg_day / 100)
    end = now_ts - now_ts % 3600          # 이번 시간대의 정시
    window = [p for p in pts if end - 3600 <= p["t"] < end]
    if len(window) < 30:                  # 장 시작 전 시간대이거나 봉이 모자라면 판단하지 않는다
        return False
    sign = 1 if chg_day > 0 else -1
    return all(sign * (p["c"] / prev_close - 1) * 100 >= threshold for p in window)


# ---------- 판단 ----------

def factor_hint(d, indices):
    """하루 등락을 지수·동종업종과 비교해 어디서 온 움직임인지 짐작한다."""
    chg = d.get("changePct")
    if chg is None:
        return None
    sym, iname = index_of(d)
    ich = (indices.get(sym) or {}).get("chg")
    peers = [p["changePct"] for p in d.get("peers") or [] if p.get("changePct") is not None]
    pavg = sum(peers) / len(peers) if peers else None
    parts = []
    if ich is not None:
        parts.append(f"{iname} {ich:+.1f}%")
    if pavg is not None:
        parts.append(f"동종업종 평균 {pavg:+.1f}%")
    if ich is not None and abs(chg - ich) < 1.5:
        why = "시장 전체 흐름을 따라간 움직임"
    elif pavg is not None and abs(chg - pavg) < 1.5:
        why = "업종 공통 요인 (업황·정책·경쟁사 소식)"
    else:
        why = "종목 고유 요인 가능성 (뉴스·공시·실적 확인)"
    if ich is not None:
        why += f", 시장 대비 {chg - ich:+.1f}%p"
    flow = ""
    dt = (d.get("dealTrend") or [None])[0]
    if dt and dt.get("foreign") is not None:
        f, o = dt["foreign"], dt.get("organ") or 0
        flow = f" · 직전 거래일 외국인 {f:+,.0f}주, 기관 {o:+,.0f}주"
    return f"{why} ({', '.join(parts)}){flow}"


def judge(code, d, ctx, cfg):
    rule = cfg["stocks"].get(code)
    if not rule or d.get("error") or not d.get("price"):
        return None
    band = bands.calc(rule, d)
    if not band:
        return None
    th, zones = cfg.get("alerts", {}), cfg["zones"]
    p = d["price"]
    r_now = bands.rank(band, p)
    last, ref, ref_label = hour_window(code, ctx["minutes"], ctx["state"], ctx["now"])
    last = last or p                                         # 미국은 지금 가격과 직전 저장 가격을 비교한다
    r_ref = bands.rank(band, ref) if ref else None
    r_last = bands.rank(band, last)
    chg_1h = (last - ref) / ref * 100 if ref else None
    chg_day = d.get("changePct")
    edge = bands.nearest_edge(band, p)

    urgent, watch = [], []
    # 경계 근처에서 네이버·Yahoo가 서로 다른 구간을 가리키면 통과로 치지 않는다
    crossed = r_ref is not None and r_last is not None and r_ref != r_last and r_last == r_now
    if crossed:
        move = f"{zones[r_ref]['label']} → {zones[r_last]['label']}"
        (urgent if r_last in (0, 4) or (r_last in (1, 3) and r_ref == 2) else watch).append(move)
    if chg_1h is not None and abs(chg_1h) >= th.get("urgentMovePct1h", 3.0):
        urgent.append(f"{ref_label} {chg_1h:+.1f}% 급변")
    day_th = th.get("urgentMovePctDay", 6.0)
    day_held = False
    if chg_day is not None and abs(chg_day) >= day_th:
        if day_move_already_alerted(code, ctx["minutes"], p, chg_day, day_th, ctx["now"]):
            day_held = True                                  # 직전 실행이 이미 울렸다
        else:
            urgent.append(f"하루 {chg_day:+.1f}% 급변")
    if not urgent:
        if day_held:
            watch.append(f"하루 {chg_day:+.1f}% 유지")
        if r_now in (0, 4) and not crossed:
            watch.append(f"{zones[r_now]['label']} 유지")
        if abs(edge["pct"]) <= th.get("nearPct", 2.0):
            watch.append(f"{edge['name']}까지 {edge['pct']:+.1f}%")

    sharp = any("급변" in u for u in urgent)                 # 급변이면 경계 통과와 겹쳐도 원인 확인을 먼저 권한다
    action = zones[r_now]["action"]
    if sharp:
        action = th.get("moveAction", action) + " (구간 대응: " + zones[r_now]["action"] + ")"
    return {
        "code": code, "name": d.get("name") or code, "currency": d.get("currency"), "price": p,
        "chgDay": chg_day, "chg1h": chg_1h, "refLabel": ref_label, "band": band, "rank": r_now,
        "zone": zones[r_now], "edge": edge, "urgent": urgent, "watch": watch, "action": action,
        "open": d.get("marketStatus") == "OPEN",
        "factor": factor_hint(d, ctx["indices"]) if (urgent or watch) else None,
        "held": code in ctx["held"],
    }


# ---------- 문장 ----------

def money(v, cur):
    return f"{v:,.0f}원" if cur == "KRW" else f"{v:,.2f} USD"


def head_line(j):
    s = f"{'📌' if j.get('held') else ''}{j['name']} {money(j['price'], j['currency'])}"
    bits = []
    if j["chgDay"] is not None:
        bits.append(f"오늘 {j['chgDay']:+.1f}%")
    if j["chg1h"] is not None:
        bits.append(f"{j['refLabel']} {j['chg1h']:+.1f}%")
    return s + (f" ({', '.join(bits)})" if bits else "")


def band_line(j):
    b, c = j["band"], j["currency"]
    return (f"하한 {money(b['lo'][0], c)}~{money(b['lo'][1], c)} · "
            f"상향 {money(b['hi'][0], c)}~{money(b['hi'][1], c)}")


def block(j, tag=""):
    lines = [f"{tag}{head_line(j)}",
             f" · 의견: {j['zone']['signal']} ({j['zone']['label']})",
             f" · 신호: {', '.join(j['urgent'] or j['watch'])}",
             f" · 밴드: {band_line(j)}",
             f" · 대응: {j['action']}"]
    if j["factor"]:
        lines.append(f" · 요인: {j['factor']}")
    return "\n".join(lines)


def eok(v):
    if v is None:
        return "-"
    return f"{v / 10000:+.1f}조" if abs(v) >= 10000 else f"{v:+,.0f}억"


def market_lines(judged, indices):
    """장 분위기를 한 줄씩: 국장은 지수 등락과 투자자별 순매수(장중 잠정), 미국장은 지수와 VIX."""
    lines = []
    if any(j["open"] and j["currency"] == "KRW" for j in judged):
        for code in ("KOSPI", "KOSDAQ"):
            try:
                m = naver.kr_market(code)
            except Exception:
                continue
            lines.append(f"{m['name']} {m['chg']:+.2f}% (외 {eok(m['foreign'])} · 기 {eok(m['organ'])}"
                         f" · 개 {eok(m['individual'])})")
    if any(j["open"] and j["currency"] == "USD" for j in judged):
        bits = [f"{name} {indices[c]['chg']:+.2f}%" for c, name in ((".IXIC", "나스닥"), (".INX", "S&P"))
                if (indices.get(c) or {}).get("chg") is not None]
        try:
            vix = naver.now(".VIX")
            bits.append(f"VIX {vix['price']:.1f}")
        except Exception:
            pass
        if bits:
            lines.append(" · ".join(bits))
    return lines


def short_line(j, signals):
    """종목 한 줄: 이름 가격 오늘등락 · 신호(또는 구간)."""
    chg = f" {j['chgDay']:+.1f}%" if j["chgDay"] is not None else ""
    tail = ", ".join(signals) if signals else j["zone"]["signal"]
    return f"{'📌' if j.get('held') else ''}{j['name']} {money(j['price'], j['currency'])}{chg} · {tail}"


def short_factor(j):
    """요인 설명에서 앞부분만 (예: '시장 전체 흐름을 따라간 움직임, 시장 대비 -0.3%p')."""
    return (j.get("factor") or "").split(" (")[0]


def build_messages(judged, now, cfg, indices=None, failed=()):
    """짧게 보낸다. 긴급은 소리 알림으로 따로, 정기 리포트는 몇 줄짜리 요약 하나.
    failed: 시세를 받지 못한 종목 코드. 있으면 리포트 끝에 한 줄로 알린다."""
    judged = sorted(judged, key=lambda j: not j.get("held"))   # 보유 종목을 앞에
    urgent = [j for j in judged if j["urgent"]]
    watch = [j for j in judged if not j["urgent"] and j["watch"]]
    held_quiet = [j for j in judged if j.get("held") and not j["urgent"] and not j["watch"]]
    rest = len(judged) - len(urgent) - len(watch) - len(held_quiet)
    hm = now.strftime("%H:%M")
    session = "·".join(n for n, cur in (("국장", "KRW"), ("미국장", "USD"))
                       if any(j["open"] and j["currency"] == cur for j in judged)) or "장외"
    msgs = []

    if urgent:
        lines = [f"🚨 {hm} 긴급 {len(urgent)}종목"]
        for j in urgent:
            lines.append("🚨 " + short_line(j, j["urgent"]) + f" ({j['zone']['short']}·{j['zone']['signal']})")
            if short_factor(j):
                lines.append(f"   → {short_factor(j)}")
        msgs.append(notify.Message(
            title=f"🚨 긴급 {len(urgent)}종목", text="\n".join(lines), urgent=True,
            push_body=" / ".join(f"{j['name']} {j['urgent'][0]}" for j in urgent)[:180],
            data={"kind": "urgent", "at": int(now.timestamp()), "items": [slim(j) for j in urgent]}))

    lines = [f"📊 {hm} {session} · 긴급 {len(urgent)} · 주의 {len(watch)}"]
    lines += market_lines(judged, indices or {})
    lines += ["🚨 " + short_line(j, j["urgent"]) for j in urgent]
    lines += ["⚠️ " + short_line(j, j["watch"]) for j in watch]
    lines += [short_line(j, []) for j in held_quiet]
    if rest:
        lines.append(f"나머지 {rest}종목 대응 없음")
    if failed:
        lines.append(f"⚠️ 시세를 받지 못한 종목 {len(failed)}개: {', '.join(failed[:6])}"
                     + (" 외" if len(failed) > 6 else ""))
    msgs.append(notify.Message(
        title="📊 1시간 리포트", text="\n".join(lines), urgent=False,
        push_body=f"긴급 {len(urgent)} · 주의 {len(watch)}",
        data={"kind": "hourly", "at": int(now.timestamp()), "items": [slim(j) for j in judged]}))
    return msgs


def slim(j):
    """앱이 받을 구조화 데이터 (푸시 data, 나중에 앱 API로도 쓴다)."""
    return {"code": j["code"], "name": j["name"], "price": j["price"], "currency": j["currency"],
            "chgDay": j["chgDay"], "chg1h": j["chg1h"], "zone": j["zone"]["id"], "signal": j["zone"]["signal"],
            "lo": j["band"]["lo"], "hi": j["band"]["hi"], "urgent": j["urgent"], "watch": j["watch"],
            "held": j.get("held", False)}


# ---------- 실행 ----------

def send_failure(codes, details, dry_run):
    """시세를 하나도 받지 못했을 때 한 번 알린다 (네이버 형식 변경·차단 등)."""
    sample = next((details[c].get("error") for c in codes if details[c].get("error")), "")
    msg = notify.Message(
        title="⚠️ 시세 조회 실패",
        text=f"⚠️ 1시간 리포트: 시세를 하나도 받지 못해 건너뛰어요 ({len(codes)}종목).\n"
             f"오류 예: {str(sample)[:200]}\n네이버 응답 형식이 바뀌었거나 막혔을 수 있어요.",
        urgent=False, push_body="시세를 받지 못해 1시간 리포트를 건너뜀", data={"kind": "error"})
    channels = [notify.Console()] if dry_run else (notify.from_env() or [notify.Console()])
    bad = notify.send_all(channels, msg)
    print("시세 조회 실패 알림 보냄" + (f" (실패: {', '.join(bad)})" if bad else ""))
    return 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="1시간 대응 전략 알림")
    ap.add_argument("--dry-run", action="store_true", help="보내지 않고 화면에 찍는다")
    ap.add_argument("--force", action="store_true", help="장이 닫혀 있어도 전 종목으로 만든다")
    args = ap.parse_args(argv)

    cfg = bands.load()
    codes = list(cfg["stocks"])
    details, indices, minutes = fetch_all(codes)
    now = datetime.now(KST)
    ctx = {"indices": indices, "minutes": minutes, "state": load_state(), "now": int(now.timestamp()),
           "held": load_holdings()}
    judged = [j for j in (judge(c, details[c], ctx, cfg) for c in codes) if j]
    if not args.dry_run:
        save_state(details, ctx["now"])                       # 다음 실행의 1시간 비교용 (미국 종목)
    failed = [c for c in codes if details[c].get("error")]
    if failed:
        print(f"시세를 받지 못한 종목: {', '.join(failed)}")
    if not args.force:
        judged = [j for j in judged if j["open"]]
        if not judged:
            if failed and len(failed) == len(codes) and now.weekday() < 5:
                # 휴장일이면 시세는 잘 오고 장만 닫혀 있다. 전부 실패한 건 데이터 쪽 문제라 조용히 넘기지 않는다
                return send_failure(codes, details, args.dry_run)
            print("장이 열린 종목이 없어 보내지 않습니다.")
            return 0

    msgs = build_messages(judged, now, cfg, indices, failed)
    channels = [notify.Console()] if args.dry_run else (notify.from_env() or [notify.Console()])
    if not args.dry_run and not notify.from_env():
        notify.explain_missing()
    bad = []
    for m in msgs:
        bad += notify.send_all(channels, m)
    print(f"보냄: 메시지 {len(msgs)}개 → {', '.join(c.name for c in channels)}"
          + (f" (실패: {', '.join(sorted(set(bad)))})" if bad else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
