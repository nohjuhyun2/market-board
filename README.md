# Market Board

지수·종목 시세 보드(`index.html`)와, 텔레그램·디스코드로 받는 알림 두 가지(장 마감 브리핑, 1시간 대응 리포트)로 이루어져 있습니다.

- 사이트 시세: `api/chart.py`(Yahoo)와 `api/stock.py`(네이버). API가 실패한 칸만 TradingView 위젯으로 대신한다.
  TradingView는 거래소 지수(나스닥·S&P·다우·VIX·KRX 전부)를 외부 위젯에서 막아서, 대체 심볼은 CFD(`FOREXCOM:NSXUSD` 등)를 쓴다.
- 알림 시세: `alerts/naver.py`(네이버 공개 JSON). 봇 차단을 우회하는 방법은 쓰지 않는다.
- 주의: `api/chart.py`는 Yahoo의 봇 차단을 브라우저 TLS 흉내(curl_cffi)로 넘는 방식이다. 네이버로 옮기는 게 다음 할 일이다.
- 옛 TradingView 전용 페이지는 `tradingview.html`에 남아 있다.

## 배포

- 비공개 GitHub 저장소 `market-board`와 Vercel 프로젝트 `market-board`를 연결해 두었다.
- `main` 브랜치에 올라가면 Vercel이 자동으로 다시 배포한다. 따로 배포 명령을 실행하지 않는다.

## 시장 브리핑 (만드는 중)

- `briefings/`: 매일 아침 n8n이 `날짜.json`과 `latest.json`을 올린다.
- 페이지는 같은 배포 안의 `briefings/latest.json`을 읽어 보여준다. 지난 파일은 요인 빈도 차트에 쓴다.
- 시세는 `~/Documents/stock-dashboard`의 로컬 서버(`server.py`, Yahoo를 curl로 받음)를 거쳐 받는다.

## claude.ai 아티팩트 (스냅샷판)

- 주소: https://claude.ai/artifact/5aWhL3fpibC1KuHHFrK6ZM (비공개, 공유는 페이지의 Share 메뉴에서)
- 아티팩트는 외부 요청(TradingView 위젯, /api 호출)이 막혀 있어서 실시간이 아니다.
  `artifact/build.py`가 `api/` 코드를 로컬에서 돌려 `artifact/data.json`에 스냅샷을 저장하고,
  `artifact/page.html`은 그 파일만 읽는다. 편집은 스냅샷 안에서 숨기기·순서 바꾸기만 된다.
- 갱신: build.py를 다시 돌린 뒤 같은 아티팩트에 다시 게시한다 (실행 방법은 build.py 맨 위).
  다시 게시할 때 `bands.json`은 저장소 맨 위 파일을 같은 이름(`bands.json`)으로 함께 올린다.
- 적정 가격 밴드: `bands.json`(저장소 맨 위, 사이트가 `/bands.json`으로 읽음)에 종목별 기준(PER 또는 PBR), 하한·상향 배수 구간, 근거, 구간별 대응을 둔다.
  가격은 적지 않고 배수만 적어서, 스냅샷의 EPS·BPS가 바뀌면 밴드도 따라 바뀐다. 알림(`alerts/`)도 이 파일을 같이 쓴다.
  구간 5개는 투자 의견(매수 적극·매수 권장·중립·매도 권장·매도 적극)과 1:1로 짝지어 있다. 규칙으로 정한 기계적 신호다.

## 장 마감 브리핑 (`alerts/daily.py`)

- 국장은 평일 16:10, 미국장은 다음 날 08:00(서울)에 보낸다. 휴장일이면 보내지 않는다. `.github/workflows/daily.yml`
- 담는 것: 지수와 최근 흐름(5일·20일, 20일선, 52주 고점 대비), 사람들의 동태, 관심·보유 종목, 뉴스 헤드라인 5개, 체크 포인트
  - 국장 동태: 투자자별 순매수(개인·외국인·기관), 프로그램 매매, 상승·하락 종목 수
  - 미국장 동태: VIX와 20일 평균 비교, 미 10년물 금리, 섹터 ETF 강약(위험 선호·회피), 필라델피아 반도체
  - 체크 포인트는 숫자에서 규칙으로 뽑은 확인거리다 (예: "외국인이 사고 개인이 판 상승", "20일선 이탈"). 매매 권유가 아니다.
- 뉴스는 구글 뉴스 RSS. CNN 공포·탐욕 지수는 자동 요청을 막아 두어 쓰지 않는다.
- 로컬 확인: `python alerts/daily.py kr --dry-run --force` (또는 `us`)

## 오늘의 주식 개념 (`alerts/concept.py`)

- 평일 19:00(서울)에 주식·경제 개념 카드 하나를 보낸다. `.github/workflows/concept.yml`
- 카드는 study 노트(`~/Documents/study/domains/econ/주제/`)를 옮긴 사본 `concepts/concepts.json`이다.
  한 줄 정의, 비유, 작동 원리, 주식에 미치는 영향, 체크·시험 포인트, 노션 링크를 원문 그대로 줄여 담는다.
- 노트를 고치거나 새로 쓰면 `python concepts/build.py`를 다시 돌리고 커밋한다 (study → 카드, 한 방향).
- 순서는 `concepts/build.py`의 ORDER(주식에 바로 쓰이는 것부터). 2026-12-03부터 평일마다 하나씩, 다 돌면 처음부터.
- 확인: `python alerts/concept.py --dry-run` (오늘 차례), `--n 5` (5번째 카드)

## 보유 종목 (`alerts/holdings.json`)

- `codes`에 보유 종목 코드를 적으면 두 알림 모두에서 📌 표시와 함께 맨 앞에 온다. 비어 있으면 관심 종목 전체를 같은 무게로 본다.
- 코드는 `bands.json`의 `stocks`와 같은 표기. 밴드가 없는 종목은 bands.json에 규칙을 먼저 추가한다.

## 1시간 대응 알림 (`alerts/run.py`)

- `alerts/run.py`: 1시간마다 시세를 받아 밴드 구간·투자 의견·대응을 정리해 보낸다. 장이 열린 종목만 다룬다.
  - 정기 리포트는 몇 줄로 짧게: 장 분위기 한두 줄, 긴급·주의 종목 한 줄씩, 보유 종목 한 줄씩, 나머지는 개수만.
    긴급은 소리 나는 알림으로 따로 먼저 보낸다 (종목 한 줄 + 요인 한 줄)
  - 장 분위기: 국장 중엔 코스피·코스닥 투자자별 순매수(장중 잠정), 미국장 중엔 나스닥·S&P·VIX
  - 1시간 변화: 국내는 네이버 1분봉, 미국은 직전 실행 때 저장한 가격(`alerts/state/`, Actions 캐시로 이어 받음)
  - **긴급**(🚨, 소리 알림을 따로 먼저 보냄): 지난 1시간 사이 밴드 진입·이탈, 1시간 ±3% 또는 하루 ±6% 급변
  - **주의**(⚠️): 밴드 경계까지 2% 안쪽, 밴드 밖에 머무는 중
  - 급하게 움직인 종목은 지수·동종업종과 비교해 변동 요인(시장 전체 / 업종 공통 / 종목 고유)을 짐작해 붙인다
  - 기준값은 `bands.json`의 `alerts`에서 바꾼다
- `alerts/bands.py`: 밴드 계산. `index.html`·`artifact/page.html`의 calcBand와 같은 규칙이라 하나를 고치면 나머지도 고친다.
- `alerts/notify.py`: 텔레그램, 디스코드, 앱 푸시(Expo). 환경변수가 있는 채널만 보낸다. 긴급은 소리, 정기 리포트는 무음.
  앱을 만들면 앱이 받은 Expo 푸시 토큰을 `EXPO_PUSH_TOKENS`에 넣는다. 푸시의 `data`에 종목별 구조화 데이터가 들어 있다.
- 실행: `.github/workflows/alerts.yml`이 평일 국장 시간(09:05~15:05)에만 매시 5분에 돌린다. 뉴욕장 시간(밤)은 돌리지 않는다. 채널 값은 저장소 Actions Secrets에 넣는다.
- 로컬 확인: `python alerts/run.py --dry-run --force` (보내지 않고 화면에 찍음, curl_cffi 필요)
- `artifact/`는 `.vercelignore`로 Vercel 배포에서 빠진다.

## 구성

- 기본 6종: 나스닥·S&P500·다우존스·코스피·코스닥·VIX
- 항목 추가·삭제·순서 변경은 화면의 `편집` 버튼, localStorage에 저장
- 기간 1일 / 1개월 / 3개월 / 1년 / 전체
- 서울·뉴욕 시장 시계 (공휴일 미반영)
