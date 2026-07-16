# notiontoprices

Notion 투자일지의 **종목마스터 DB '현재가'를 장중 30분마다 자동 갱신**하는 GitHub Actions 스크립트.

국내주식·ETF·해외주식은 한국투자증권(KIS) 오픈API에서, 암호화폐는 업비트에서 시세를 가져와
`현재가`(number) 속성에만 써넣는다. 평가금액·미실현손익·수익률은 Notion 수식/롤업이 알아서
재계산하므로 이 스크립트는 건드리지 않는다.

## 구조

```
.github/workflows/update-prices.yml   # 스케줄 + 실행 정의
scripts/update_notion_prices.py       # 전체 로직
tests/test_parsing.py                 # API 응답 파싱 자체 점검
requirements.txt
.env.example                          # 필요한 환경변수 목록
```

## 준비

### 1. API 키 발급

| 키 | 발급처 |
|---|---|
| `KIS_APP_KEY`, `KIS_APP_SECRET` | [KIS 오픈API 포털](https://apiportal.koreainvestment.com)에서 앱 등록 (실전투자) |
| `NOTION_TOKEN` | [Notion 내부 통합](https://www.notion.so/my-integrations) 생성 후 시크릿 복사 |
| `NOTION_DB_ID` | 종목마스터 DB 페이지 URL의 32자리 hex |

`NOTION_TOKEN`을 만든 뒤 **종목마스터 DB 페이지에서 해당 통합을 연결**해야 한다
(DB 우측 상단 `...` → 연결 → 통합 선택). 이걸 빼먹으면 조회가 404로 실패한다.

### 2. GitHub Secrets 등록

저장소 → Settings → Secrets and variables → Actions → New repository secret 으로
위 4개를 그대로 등록한다. 코드에는 키가 하나도 들어 있지 않다.

### 3. Notion DB 스키마

스크립트가 기대하는 속성 이름. 다르면 `scripts/update_notion_prices.py` 상단의
`PROP_*` 상수만 고치면 된다.

| 속성 | 타입 | 값 |
|---|---|---|
| `종목명` | title | 아무 이름 |
| `티커` | rich_text | 국내는 6자리 코드(`005930`), 해외는 심볼(`AAPL`), 코인은 심볼(`BTC`) |
| `자산군` | select | `국내주식` / `해외주식` / `ETF/펀드` / `암호화폐` |
| `통화` | select | `KRW` / `USD` / `ETC` |
| `현재가` | number | 스크립트가 덮어쓰는 유일한 속성 |

티커가 비어 있는 행은 건너뛴다.

## 실행

**전부 GitHub Actions에서 돈다. 로컬에 아무것도 설치할 필요 없다.**

- **자동**: 아래 스케줄대로 알아서 실행된다.
- **수동**: Actions 탭 → Update Notion Prices → Run workflow.
  - `dry run` 체크박스를 켜면 시세 조회만 하고 Notion에는 쓰지 않는다.
    Secrets를 등록한 직후, 티커·자산군이 제대로 매칭되는지 확인할 때 한 번 켜서 돌려보면 좋다.

<details>
<summary>로컬에서 돌리고 싶다면 (선택)</summary>

```bash
pip install -r requirements.txt
cp .env.example .env    # 값 채우고 export 하거나 셸에 직접 지정

python scripts/update_notion_prices.py --dry-run   # 조회만, Notion 안 건드림
python scripts/update_notion_prices.py             # 실제 갱신
```
</details>

## 스케줄

cron은 UTC 기준이고, **장이 열려 있을 때만** 돈다. 24시간 돌려봐야 같은 종가를 다시 쓸 뿐이다.

| 대상 | cron | 실제 시간 |
|---|---|---|
| 국내장 | `*/30 0-6 * * 1-5` | 평일 09:00~15:30 KST |
| 미국장 | `*/30 13-21 * * 1-5` | 평일 09:30~16:00 ET |

주기를 바꾸려면 `.github/workflows/update-prices.yml`의 cron 줄만 고친다.

알아둘 것:

- **코인은 24시간 거래되지만 위 시간대에만 갱신된다.** 새벽 코인 시세가 필요하면 `- cron: '*/30 * * * *'` 한 줄을 추가하면 되지만, Actions 사용량이 4배로 뛴다.
- GitHub의 스케줄은 정확하지 않다. 부하가 몰리면 몇 분에서 십수 분 밀리고, 드물게 건너뛴다. 분 단위 정확도가 필요한 용도로는 부적합하다.
- 미국장 cron은 서머타임 기준이라 겨울(EST)에는 개장 첫 1시간이 비고, 대신 여름에는 개장 전 1시간을 헛돈다. 그 정도는 감수한 설정이다.

## 동작 방식

1. Notion DB의 모든 행을 페이지네이션으로 읽는다.
2. 행마다 `자산군`으로 시세 소스를 고른다.
   - `국내주식`, `ETF/펀드` → KIS `inquire-price`
   - `해외주식` → KIS `overseas-price`, 거래소를 `NAS` → `NYS` → `AMS` 순으로 시도
   - `암호화폐` → 업비트 `ticker` (`통화`가 `KRW`면 원화 마켓, 아니면 USDT 마켓)
3. `현재가`를 PATCH한다. 한 종목이 실패해도 나머지는 계속 진행한다.

429/5xx는 `urllib3` 재시도(백오프 4회, `Retry-After` 존중)로 자동 처리된다.

## 문제 해결

로그는 Actions 탭의 각 실행에서 볼 수 있다. 종목별로 `o`(성공) / `x`(실패) / `-`(건너뜀)로 찍힌다.

| 증상 | 원인 |
|---|---|
| `환경변수가 비어 있습니다` | Secrets 이름 오타이거나 미등록 |
| Notion 404 | 통합이 DB에 연결되지 않음 (준비 1단계 참고) |
| `KIS EGW00133` | 토큰 발급 분당 1회 제한. 수동 실행이 겹쳤을 때 발생, 1분 뒤 재실행 |
| `KIS EGW00121` | APP_KEY/SECRET 불일치, 또는 모의투자 키를 실전 도메인에 사용 |
| 해외주식만 전부 실패 | KIS 해외 시세는 **신청이 별도**다. 포털에서 해외주식 시세 사용 신청을 했는지 확인 |
| 코인 조회 실패 | 업비트에 해당 마켓이 없음 (예: `USDT-XXX` 미상장) |

KIS 오류는 이제 `msg_cd`/`msg1`이 그대로 로그에 찍히므로, 위 표에 없는 코드는
[KIS 포털 문서](https://apiportal.koreainvestment.com)에서 코드로 검색하면 된다.

## 알려진 한계

- KIS 접근토큰을 실행마다 새로 발급받는다. 토큰은 24시간 유효하지만 실행 간격이 30분이라 문제되지 않는다. 간격을 1분 밑으로 줄이면 캐시가 필요하다.
- 국내장 cron이 06:30 UTC가 아니라 06:59까지 돌아서 장 마감 후 한두 번 헛돈다. 종가를 다시 쓰는 것뿐이라 무해하다.
- 시세는 실시간이 아니라 KIS 기준 지연 시세다.
