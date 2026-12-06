"""퇴근길 주식 개념 한 개. 평일 19:00(서울)에 concepts/concepts.json에서 하나씩 차례로 보낸다.

순서는 START(첫 발송일)부터 센 평일 수로 정한다. 저장해 둘 상태가 없어서 Actions 캐시가 필요 없다.
카드를 다 돌면 처음부터 다시 돈다. 카드는 study 노트를 옮긴 사본이다 (concepts/build.py).
남은 새 카드가 5개일 때, 마지막 카드일 때, 복습 회차를 시작할 때 "새 개념을 추가하라"는 한 줄을 붙인다.
새 카드는 목록 끝에 붙으니, 마지막 카드 전에 추가하면 이어서 나온다.

  python alerts/concept.py             오늘 차례 카드를 보낸다
  python alerts/concept.py --dry-run   보내지 않고 화면에 찍는다
  python alerts/concept.py --n 5       5번째 카드(1부터)를 찍어 본다
"""
import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import notify  # noqa: E402

KST = ZoneInfo("Asia/Seoul")
CARDS_PATH = Path(__file__).resolve().parent.parent / "concepts" / "concepts.json"
START = date(2026, 12, 3)      # 첫 카드를 보내는 날


def weekdays_between(a, b):
    """a부터 b 전날까지의 평일 수."""
    n, d = 0, a
    while d < b:
        if d.weekday() < 5:
            n += 1
        d += timedelta(days=1)
    return n


ADD_HINT = "Claude에게 \"개념 10개 추가해줘\"라고 말하면 study 노트·노션·카드에 함께 추가돼요."


def reminder(n, total, rnd):
    """카드가 떨어져 갈 때 새 개념을 추가하라고 알려 준다."""
    left = total - n
    if left == 5:
        return f"📌 남은 새 카드 5개. 다 보면 처음부터 다시 나와요. {ADD_HINT}"
    if left == 0:
        return f"📌 마지막 카드예요. 다음부터는 1번부터 다시 나와요. 새 개념을 추가할 때예요. {ADD_HINT}"
    if rnd >= 2 and n == 1:
        return f"📌 {rnd}회차(복습)를 시작해요. 새 개념을 넣을 때예요. {ADD_HINT}"
    return None


def text_of(c, n, total, rnd=1):
    head = f"📚 오늘의 주식 개념 ({n}/{total}" + (f" · {rnd}회차" if rnd >= 2 else "") + ")"
    lines = [head, "", f"{c['icon']} {c['title']}" + (f" · {c['en']}" if c["en"] else "")]
    if c["definition"]:
        lines += ["", c["definition"]]
    if c["analogy"]:
        lines += ["", "🚗 비유" + (f": {c['analogyTitle']}" if c["analogyTitle"] else "")] + [f"· {x}" for x in c["analogy"]]
    if c["how"]:
        lines += ["", "⚙️ 어떻게 작동하나"] + [f"{i}. {x}" for i, x in enumerate(c["how"], 1)]
    if c["impact"]:
        lines += ["", f"📈 {c['impactTitle']}"] + [f"· {x}" for x in c["impact"]]
    if c["check"]:
        lines += ["", f"✅ {c['checkTitle']}"] + [f"· {x}" for x in c["check"]]
    if c["notion"]:
        lines += ["", f"🔗 전체 노트(노션): {c['notion']}"]
    note = reminder(n, total, rnd)
    if note:
        lines += ["", note]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="오늘의 주식 개념")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--n", type=int, help="몇 번째 카드를 보낼지 (1부터, 확인용)")
    args = ap.parse_args(argv)

    cards = json.loads(CARDS_PATH.read_text(encoding="utf-8"))["cards"]
    today = datetime.now(KST).date()
    passed = weekdays_between(START, today)
    idx = (args.n - 1) if args.n else passed % len(cards)
    rnd = 1 if args.n else passed // len(cards) + 1
    c = cards[idx]
    msg = notify.Message(title=f"📚 {c['title']}", text=text_of(c, idx + 1, len(cards), rnd), urgent=False,
                         push_body=c["definition"][:180], data={"kind": "concept", "index": idx, "title": c["title"]})
    channels = [notify.Console()] if args.dry_run else (notify.from_env() or [notify.Console()])
    if not args.dry_run and not notify.from_env():
        notify.explain_missing()
    bad = notify.send_all(channels, msg)
    print(f"{idx + 1}번 '{c['title']}' 보냄 → {', '.join(ch.name for ch in channels)}"
          + (f" (실패: {', '.join(bad)})" if bad else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
