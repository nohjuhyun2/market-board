"""적정 가격 밴드 계산. index.html·artifact/page.html의 calcBand와 같은 규칙이다 (하나를 고치면 나머지도 고친다).

밴드 가격 = 기준값 × 배수 (배수 구간은 저장소 맨 위 bands.json. 사이트가 /bands.json으로 읽는다)
  · m=per : 추정EPS, 없으면 최근 EPS
  · m=pbr : BPS (div가 있으면 나눠서 환산. 예: 버크셔 A주 → B주)
구간(rank): 0 하한 밴드 아래 · 1 하한 밴드 안 · 2 두 밴드 사이 · 3 상향 밴드 안 · 4 상향 밴드 위
"""
import json
import re
from pathlib import Path

BANDS_PATH = Path(__file__).resolve().parent.parent / "bands.json"
NUM_RE = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?")
EDGE_NAMES = ["하한 밴드 하단", "하한 밴드 상단", "상향 밴드 하단", "상향 밴드 상단"]


def num(s):
    if s is None:
        return None
    m = NUM_RE.search(str(s))
    return float(m.group().replace(",", "")) if m else None


def load(path=BANDS_PATH):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def calc(rule, detail):
    """종목 상세(api/stock.detail 응답)로 밴드 가격을 만든다. 기준값이 없으면 None."""
    ind = {i.get("code"): i.get("value") for i in detail.get("indicators") or []}
    pick = lambda k: detail[k] if detail.get(k) is not None else num(ind.get(k))   # api/stock 응답의 eps·cnsEps·bps 칸, 없으면 지표 목록
    if rule["m"] == "per":
        f, t = pick("cnsEps"), pick("eps")
        if f and f > 0:
            base, label = f, "추정EPS"
        elif t and t > 0:
            base, label = t, "최근 EPS"
        else:
            return None
    else:
        b = pick("bps")
        if not (b and b > 0):
            return None
        base, label = b / rule.get("div", 1), ("BPS(B주 환산)" if rule.get("div") else "BPS")
    return {
        "base": base, "label": label, "mult": "PER" if rule["m"] == "per" else "PBR",
        "lo": [x * base for x in rule["lo"]], "hi": [x * base for x in rule["hi"]],
    }


def rank(band, price):
    lo, hi = band["lo"], band["hi"]
    if price < lo[0]:
        return 0
    if price <= lo[1]:
        return 1
    if price < hi[0]:
        return 2
    if price <= hi[1]:
        return 3
    return 4


def nearest_edge(band, price):
    """가장 가까운 밴드 경계와 거리(%). 양수면 위쪽, 음수면 아래쪽 경계."""
    edges = band["lo"] + band["hi"]
    i = min(range(4), key=lambda k: abs(edges[k] - price))
    return {"name": EDGE_NAMES[i], "price": edges[i], "pct": (edges[i] - price) / price * 100}
