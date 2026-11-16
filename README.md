# Market Board

서버가 필요 없는 단일 HTML입니다. 시세는 TradingView 임베드 위젯이 담당합니다.
여기에 매일 아침 "왜 움직였나"를 정리한 시장 브리핑을 붙입니다 (만드는 중).

## 배포

- 비공개 GitHub 저장소 `market-board`와 Vercel 프로젝트 `market-board`를 연결해 두었다.
- `main` 브랜치에 올라가면 Vercel이 자동으로 다시 배포한다. 따로 배포 명령을 실행하지 않는다.

## 시장 브리핑 (만드는 중)

- `briefings/`: 매일 아침 n8n이 `날짜.json`과 `latest.json`을 올린다.
- 페이지는 같은 배포 안의 `briefings/latest.json`을 읽어 보여준다. 지난 파일은 요인 빈도 차트에 쓴다.
- 시세는 `~/Documents/stock-dashboard`의 로컬 서버(`server.py`, Yahoo를 curl로 받음)를 거쳐 받는다.

## 안 되는 곳

claude.ai 아티팩트에는 올릴 수 없습니다. 아티팩트는 CSP로 외부 스크립트 호스트를
제한하는데 TradingView가 허용 목록에 없어 위젯이 로드되지 않습니다.

## 구성

- 기본 6종: 나스닥·S&P500·다우존스·코스피·코스닥·VIX
- 항목 추가·삭제·순서 변경은 화면의 `편집` 버튼, localStorage에 저장
- 기간 1일 / 1개월 / 3개월 / 1년 / 전체
- 서울·뉴욕 시장 시계 (공휴일 미반영)
