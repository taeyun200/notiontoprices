#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Notion 투자일지 - 종목마스터 '현재가' 자동 갱신 (한국투자증권 KIS + 업비트)
------------------------------------------------------------------------
- 국내주식 / ETF·펀드 / 해외주식  → 한국투자증권 KIS 오픈API
- 암호화폐                         → 업비트 오픈API (증권사 API는 코인 미지원)
- 조회한 현재가를 종목마스터의 '현재가'(number) 속성에만 써넣는다.
  평가금액·미실현손익·미실현수익률은 Notion 수식/롤업이 자동 재계산한다.

사용법:
    python scripts/update_notion_prices.py            # 갱신 실행
    python scripts/update_notion_prices.py --dry-run  # 조회만, Notion 쓰기 없음

환경변수는 README.md 참고.
"""

import argparse
import os
import sys
import time

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# ─────────────────────────────────────────────────────────────
# 1. 설정 (전부 환경변수. .env.example 참고)
# ─────────────────────────────────────────────────────────────
KIS_APP_KEY    = os.environ.get("KIS_APP_KEY", "")
KIS_APP_SECRET = os.environ.get("KIS_APP_SECRET", "")
NOTION_TOKEN   = os.environ.get("NOTION_TOKEN", "")
DATABASE_ID    = os.environ.get("NOTION_DB_ID", "")

# Notion 속성 이름 (본인 DB와 다르면 여기만 수정)
PROP_TICKER = "티커"     # rich_text
PROP_ASSET  = "자산군"   # select: 국내주식 / 해외주식 / ETF/펀드 / 암호화폐
PROP_NAME   = "종목명"   # title
PROP_CCY    = "통화"     # select: KRW / USD / ETC
PROP_PRICE  = "현재가"   # number  ← 이 값을 갱신

# KIS 실전투자 도메인 (모의투자는 openapivts.koreainvestment.com:29443)
KIS_BASE = "https://openapi.koreainvestment.com:9443"
# 해외주식 거래소 코드: 티커별로 순서대로 시도 (나스닥/뉴욕/아멕스)
OVERSEAS_EXCHANGES = ["NAS", "NYS", "AMS"]

NOTION_VERSION = "2022-06-28"

# 429/5xx는 백오프 재시도. Notion은 초당 3회, KIS는 초당 20회 제한.
_retry = Retry(
    total=4,
    backoff_factor=1.0,
    status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["GET", "POST", "PATCH"],
    respect_retry_after_header=True,
)
http = requests.Session()
http.mount("https://", HTTPAdapter(max_retries=_retry))


def notion_headers():
    return {
        "Authorization": f"Bearer {NOTION_TOKEN}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }


# ─────────────────────────────────────────────────────────────
# 2. KIS 인증 (접근토큰 발급)
# ─────────────────────────────────────────────────────────────
# ponytail: 실행마다 토큰 재발급. 토큰은 24h 유효하고 발급은 분당 1회 제한이라
# 실행 간격을 1분 밑으로 줄이면 캐시(Actions cache 등)가 필요해진다.
_kis_token = None


def kis_token():
    global _kis_token
    if _kis_token:
        return _kis_token
    body = {
        "grant_type": "client_credentials",
        "appkey": KIS_APP_KEY,
        "appsecret": KIS_APP_SECRET,
    }
    r = http.post(f"{KIS_BASE}/oauth2/tokenP", json=body, timeout=30)
    r.raise_for_status()
    data = r.json()
    if "access_token" not in data:
        raise RuntimeError(f"KIS 토큰 발급 실패: {data}")
    _kis_token = data["access_token"]
    return _kis_token


def kis_headers(tr_id):
    return {
        "content-type": "application/json; charset=utf-8",
        "authorization": f"Bearer {kis_token()}",
        "appkey": KIS_APP_KEY,
        "appsecret": KIS_APP_SECRET,
        "tr_id": tr_id,
        "custtype": "P",   # 개인
    }


def kis_get(url, tr_id, params):
    """KIS는 실패해도 HTTP 200 + rt_cd='1'로 응답한다. 이걸 예외로 올린다."""
    r = http.get(url, headers=kis_headers(tr_id), params=params, timeout=30)
    r.raise_for_status()
    data = r.json()
    if data.get("rt_cd") != "0":
        raise RuntimeError(f"KIS {data.get('msg_cd')}: {str(data.get('msg1', '')).strip()}")
    return data.get("output") or {}


def to_price(val):
    """KIS/업비트는 숫자를 문자열로 준다. 빈 값·0은 '시세 없음'으로 취급."""
    try:
        price = float(val)
    except (TypeError, ValueError):
        return None
    return price if price > 0 else None


# ─────────────────────────────────────────────────────────────
# 3. 시세 조회
# ─────────────────────────────────────────────────────────────
def kis_domestic_price(code):
    """국내주식·ETF 현재가 (원). code = 6자리 숫자."""
    out = kis_get(
        f"{KIS_BASE}/uapi/domestic-stock/v1/quotations/inquire-price",
        "FHKST01010100",
        {"fid_cond_mrkt_div_code": "J", "fid_input_iscd": code},
    )
    return to_price(out.get("stck_prpr"))


def kis_overseas_price(ticker):
    """해외주식 현재가 (해당 통화). 거래소를 순서대로 시도."""
    errors = []
    for excd in OVERSEAS_EXCHANGES:
        try:
            out = kis_get(
                f"{KIS_BASE}/uapi/overseas-price/v1/quotations/price",
                "HHDFS00000300",
                {"AUTH": "", "EXCD": excd, "SYMB": ticker},
            )
        except (RuntimeError, requests.RequestException) as e:
            errors.append(f"{excd}: {e}")
            continue
        price = to_price(out.get("last"))
        if price is not None:
            return price
        time.sleep(0.2)
    if errors:
        raise RuntimeError("; ".join(errors))
    return None


def upbit_price(ticker, currency):
    """암호화폐 현재가. 통화가 KRW면 원, 아니면 USDT(≈달러) 기준."""
    quote = "KRW" if currency == "KRW" else "USDT"
    market = f"{quote}-{ticker.upper()}"
    r = http.get("https://api.upbit.com/v1/ticker",
                 params={"markets": market}, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"업비트 {r.status_code}: {r.text[:100]}")
    data = r.json()
    if not data:
        return None
    return to_price(data[0].get("trade_price"))


def get_price(ticker, asset, currency):
    """성공 시 (price, None), 실패 시 (None, 사유)."""
    ticker = ticker.strip()
    try:
        if asset in ("국내주식", "ETF/펀드"):
            return kis_domestic_price(ticker), None
        if asset == "해외주식":
            return kis_overseas_price(ticker.upper()), None
        if asset == "암호화폐":
            return upbit_price(ticker, currency), None
        return None, f"모르는 자산군: '{asset}'"
    except Exception as e:
        return None, str(e)


# ─────────────────────────────────────────────────────────────
# 4. Notion DB 조회 / 업데이트
# ─────────────────────────────────────────────────────────────
def query_all_rows():
    url = f"https://api.notion.com/v1/databases/{DATABASE_ID}/query"
    rows, cursor = [], None
    while True:
        body = {"page_size": 100}
        if cursor:
            body["start_cursor"] = cursor
        r = http.post(url, headers=notion_headers(), json=body, timeout=30)
        r.raise_for_status()
        data = r.json()
        rows.extend(data["results"])
        if not data.get("has_more"):
            break
        cursor = data["next_cursor"]
    return rows


def read_text(prop):
    if not prop:
        return ""
    if prop["type"] == "title":
        return "".join(t["plain_text"] for t in prop["title"])
    if prop["type"] == "rich_text":
        return "".join(t["plain_text"] for t in prop["rich_text"])
    return ""


def read_select(prop):
    if prop and prop["type"] == "select" and prop["select"]:
        return prop["select"]["name"]
    return ""


def update_price(page_id, price):
    url = f"https://api.notion.com/v1/pages/{page_id}"
    body = {"properties": {PROP_PRICE: {"number": price}}}
    r = http.patch(url, headers=notion_headers(), json=body, timeout=30)
    r.raise_for_status()


# ─────────────────────────────────────────────────────────────
# 5. 메인
# ─────────────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser(description="Notion 종목마스터 현재가 갱신")
    ap.add_argument("--dry-run", action="store_true",
                    help="시세 조회만 하고 Notion에 쓰지 않음")
    args = ap.parse_args()

    missing = [n for n, v in [("NOTION_TOKEN", NOTION_TOKEN),
                              ("NOTION_DB_ID", DATABASE_ID),
                              ("KIS_APP_KEY", KIS_APP_KEY),
                              ("KIS_APP_SECRET", KIS_APP_SECRET)] if not v]
    if missing:
        sys.exit(f"환경변수가 비어 있습니다: {', '.join(missing)}")

    rows = query_all_rows()
    print(f"종목 {len(rows)}개 조회{' (dry-run)' if args.dry_run else ''}\n")

    ok, fail, skip = 0, 0, 0
    for row in rows:
        props    = row["properties"]
        name     = read_text(props.get(PROP_NAME))
        ticker   = read_text(props.get(PROP_TICKER))
        asset    = read_select(props.get(PROP_ASSET))
        currency = read_select(props.get(PROP_CCY))

        if not ticker:
            print(f"  - 건너뜀: '{name}' (티커 없음)")
            skip += 1
            continue

        price, err = get_price(ticker, asset, currency)
        if price is None:
            print(f"  x {name} ({ticker}/{asset}) 조회 실패: {err or '시세 없음'}")
            fail += 1
            continue

        if args.dry_run:
            print(f"  = {name} ({ticker}) -> {price:,.4g} (쓰기 생략)")
            ok += 1
            continue

        try:
            update_price(row["id"], round(price, 4))
            print(f"  o {name} ({ticker}) -> {price:,.4g}")
            ok += 1
        except Exception as e:
            print(f"  x {name} 업데이트 실패: {e}")
            fail += 1
        time.sleep(0.35)   # Notion 초당 3회 제한 여유

    print(f"\n완료: 성공 {ok}, 실패 {fail}, 건너뜀 {skip}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
