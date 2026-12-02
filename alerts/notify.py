"""알림 보내기. 채널은 환경변수로 켠다 (값이 있는 채널만 보낸다).

  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID   텔레그램 봇
  DISCORD_WEBHOOK_URL                    디스코드 채널 웹훅
  EXPO_PUSH_TOKENS                       앱 푸시 (Expo 푸시 토큰, 쉼표로 여러 개). 앱을 만들면 앱이 받은 토큰을 넣는다.

긴급(urgent) 메시지는 소리·진동이 울리게, 정기 리포트는 조용히 보낸다.
  · 텔레그램: 정기 리포트는 disable_notification
  · 앱 푸시: 긴급은 priority high + 소리 + 'urgent' 채널, 정기 리포트는 normal·무음
새 채널(예: 직접 만든 앱 서버, FCM)은 send(msg)를 가진 클래스를 하나 더 만들어 from_env에 넣으면 된다.
"""
import json
import os
import urllib.request
from dataclasses import dataclass, field

TIMEOUT = 15


@dataclass
class Message:
    title: str
    text: str                       # 채팅용 전체 본문
    urgent: bool = False
    push_body: str = ""             # 앱 푸시 알림에 보일 짧은 본문 (없으면 text 앞부분)
    data: dict = field(default_factory=dict)   # 앱이 받아 화면을 그릴 구조화 데이터


def _post(url, payload, headers=None):
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        body = r.read().decode("utf-8", "replace")
    return json.loads(body) if body.strip().startswith(("{", "[")) else body


def _chunks(text, limit):
    """줄 단위로 limit 글자 안쪽으로 자른다 (텔레그램 4096, 디스코드 2000 제한)."""
    out, cur = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            out.append(line[:limit]); line = line[limit:]
        if len(cur) + len(line) + 1 > limit:
            out.append(cur); cur = ""
        cur = f"{cur}\n{line}" if cur else line
    if cur:
        out.append(cur)
    return out


class Console:
    name = "console"

    def send(self, msg):
        print(("🔔 소리 알림" if msg.urgent else "🔕 조용한 알림") + f" · {msg.title}")
        print(msg.text)
        print("-" * 60)


class Telegram:
    name = "telegram"

    def __init__(self, token, chat_id):
        self.url = f"https://api.telegram.org/bot{token}/sendMessage"
        self.chat_id = chat_id

    def send(self, msg):
        for part in _chunks(msg.text, 4000):
            _post(self.url, {"chat_id": self.chat_id, "text": part,
                             "disable_notification": not msg.urgent,
                             "link_preview_options": {"is_disabled": True}})


class Discord:
    name = "discord"

    def __init__(self, webhook):
        self.url = webhook

    def send(self, msg):
        for part in _chunks(msg.text, 1900):
            _post(self.url, {"content": part, "allowed_mentions": {"parse": []}},
                  {"User-Agent": "market-board-alerts"})


class ExpoPush:
    """Expo 푸시 서비스로 iOS·안드로이드 앱에 보낸다. https://docs.expo.dev/push-notifications/sending-notifications/"""
    name = "expo"
    URL = "https://exp.host/--/api/v2/push/send"

    def __init__(self, tokens):
        self.tokens = tokens

    def send(self, msg):
        body = msg.push_body or msg.text[:180]
        batch = [{
            "to": t, "title": msg.title, "body": body, "data": msg.data,
            "priority": "high" if msg.urgent else "normal",
            "sound": "default" if msg.urgent else None,
            "channelId": "urgent" if msg.urgent else "hourly",     # 안드로이드 알림 채널 (앱에서 같은 이름으로 만든다)
            "interruptionLevel": "time-sensitive" if msg.urgent else "passive",  # iOS
        } for t in self.tokens]
        for i in range(0, len(batch), 100):                        # Expo는 요청당 100개까지
            _post(self.URL, batch[i:i + 100], {"Accept": "application/json"})


def from_env(env=os.environ):
    out = []
    if env.get("TELEGRAM_BOT_TOKEN") and env.get("TELEGRAM_CHAT_ID"):
        out.append(Telegram(env["TELEGRAM_BOT_TOKEN"], env["TELEGRAM_CHAT_ID"]))
    if env.get("DISCORD_WEBHOOK_URL"):
        out.append(Discord(env["DISCORD_WEBHOOK_URL"]))
    tokens = [t.strip() for t in env.get("EXPO_PUSH_TOKENS", "").split(",") if t.strip()]
    if tokens:
        out.append(ExpoPush(tokens))
    return out


def explain_missing(env=os.environ):
    """채널이 하나도 안 켜졌을 때 어떤 값이 비었는지 이름과 글자 수만 찍는다 (값은 찍지 않는다)."""
    names = ["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "DISCORD_WEBHOOK_URL", "EXPO_PUSH_TOKENS"]
    print("보낼 채널이 없어 화면에만 찍습니다. 환경변수 글자 수: "
          + ", ".join(f"{n}={len(env.get(n, '').strip())}" for n in names))


def send_all(notifiers, msg):
    """한 채널이 실패해도 나머지는 보낸다. 실패한 채널 이름을 돌려준다."""
    failed = []
    for n in notifiers:
        try:
            n.send(msg)
        except Exception as e:                                     # 토큰 값은 찍지 않는다
            print(f"[{n.name}] 보내기 실패: {type(e).__name__} {getattr(e, 'code', '')}")
            failed.append(n.name)
    return failed
