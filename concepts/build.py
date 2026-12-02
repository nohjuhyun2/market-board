"""study의 주식·경제 개념 노트를 텔레그램용 짧은 카드로 옮긴다 (study → 이 파일, 한 방향).

원본은 ~/Documents/study/domains/econ/주제/*.md 이다. 카드 내용은 원본 문장을 그대로 옮기고 줄이기만 한다.
노트를 고치거나 새로 쓰면 이 스크립트를 다시 돌려 concepts.json을 만든 뒤 커밋한다.
GitHub Actions는 study 폴더를 볼 수 없어서, 만든 결과(concepts.json)를 저장소에 둔다.

  python concepts/build.py            # 기본 경로의 study 노트로 만든다
  python concepts/build.py <폴더>     # 다른 폴더의 노트로 만든다
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_SRC = Path.home() / "Documents" / "study" / "domains" / "econ" / "주제"

# 주식 공부에 바로 쓰이는 것부터 (여기 없는 노트는 뒤에 이름순으로 붙는다)
ORDER = [
    "재무제표 읽기", "밸류에이션 지표 (PER·PBR·ROE)", "배당과 자사주 (주주환원)", "ETF와 인덱스 투자",
    "공매도", "레버리지", "환율과 주가", "기준금리와 중앙은행", "국채 금리", "수익률 곡선과 장단기 금리차",
    "인플레이션과 물가지수", "경기순환과 경기지표", "양적완화(QE)와 양적긴축(QT)", "채권 기초 (듀레이션·신용 스프레드)",
    "자본비용과 자본구조 (WACC)", "CDS (신용부도스와프)", "캐리 트레이드", "환율 결정 이론 (구매력평가·금리평가)",
    "GDP와 경제성장", "국제수지와 경상수지", "통화량과 통화승수", "재정정책과 승수효과", "실업과 필립스 곡선",
    "마이너스 금리", "YCC (수익률곡선 통제)", "일본 금리", "서브프라임 모기지", "MBS·CDO (증권화)",
    "모기지 (주택담보대출)", "뱅크런과 예금보험", "비교우위와 관세", "브렉시트 (Brexit)", "수요와 공급", "탄력성",
    "시장 구조와 게임이론", "시장 실패와 정보 비대칭", "경영전략 프레임워크 (SWOT·5 Forces·BCG)",
    "마케팅 기초 (STP·4P·PLC)", "인사조직 핵심 이론",
]


def plain(s):
    """마크다운 강조·위키링크를 걷어 낸다 (텔레그램은 일반 텍스트로 보낸다)."""
    s = re.sub(r"\[\[([^\]|]+)\|?([^\]]*)\]\]", lambda m: m.group(2) or m.group(1), s)
    return s.replace("**", "").replace("`", "").strip()


def frontmatter(text):
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    meta = {}
    if m:
        for line in m.group(1).splitlines():
            k, _, v = line.partition(":")
            if v.strip() and not line.startswith(" "):
                meta[k.strip()] = v.strip().strip('"')
    return meta, text[m.end():] if m else text


def sections(body):
    out, cur = {}, None
    for line in body.splitlines():
        if line.startswith("## "):
            cur = line[3:].strip()
            out[cur] = []
        elif cur:
            out[cur].append(line)
    return out


def items(lines, n):
    """글머리표·번호 목록의 앞 n개."""
    got = []
    for line in lines:
        m = re.match(r"^\s*(?:[-*]|\d+\.)\s+(.*)", line)
        if m and not line.startswith("  "):
            got.append(plain(m.group(1)))
        if len(got) >= n:
            break
    return got


def card(path):
    meta, body = frontmatter(path.read_text(encoding="utf-8"))
    secs = sections(body)
    d = re.search(r"^> \*\*한 줄 정의\*\*:\s*(.*)$", body, re.M)
    analogy_key = next((k for k in secs if k.startswith("비유")), None)
    impact_key = next((k for k in secs if k.startswith("주식")), None)
    check_key = next((k for k in secs if k in ("볼 때 체크할 것", "시험 포인트")), None)
    return {
        "title": path.stem, "icon": meta.get("icon", "📘"), "en": meta.get("en", ""),
        "definition": plain(d.group(1)) if d else "",
        "analogyTitle": analogy_key.split(":", 1)[1].strip() if analogy_key and ":" in analogy_key else "",
        "analogy": items(secs.get(analogy_key, []), 2),
        "how": items(secs.get("어떻게 작동하나", []), 4),
        "impactTitle": impact_key or "", "impact": items(secs.get(impact_key, []), 3),
        "checkTitle": check_key or "", "check": items(secs.get(check_key, []), 3),
        "notion": meta.get("notion", ""),
    }


def main():
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_SRC
    files = {p.stem: p for p in src.glob("*.md") if not p.name.startswith("_")}
    order = [t for t in ORDER if t in files] + sorted(t for t in files if t not in ORDER)
    cards = [card(files[t]) for t in order]
    empty = [c["title"] for c in cards if not c["definition"]]
    out = HERE / "concepts.json"
    out.write_text(json.dumps({"source": "study/domains/econ/주제", "count": len(cards), "cards": cards},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(cards)}개 카드 → {out}" + (f" (한 줄 정의 없음: {', '.join(empty)})" if empty else ""))


if __name__ == "__main__":
    main()
