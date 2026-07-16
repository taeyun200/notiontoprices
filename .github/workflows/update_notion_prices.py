#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Notion 투자일지 - 종목마스터 '현재가' 자동 갱신 (한국투자증권 KIS + 업비트)
------------------------------------------------------------------------
- 국내주식 / ETF·펀드 / 해외주식  → 한국투자증권 KIS 오픈API
- 암호화폐                         → 업비트 오픈API (증권사 API는 코인 미지원)
- 조회한 현재가를 종목마스터의 '현재가'(number) 속성에만 써넣는다.
  평가금액·미실현손익·미실현수익률은 Notion 수식/롤업이 자동 재계산한다.

필요할 때 실행:  python update_notion_prices.py
"""

import os
import sys
import time

import requests

# ─────────────────────────────────────────────────────────────
# 1. 설정  (환경변수 권장. 없으면 아래 따옴표 사이에 직접 입력)
# ─────────────────────────────────────────────────────────────
# 한국투자증권 KIS: https://apiportal.koreainvestment.com 에서 앱 등록 후 발급
KIS_APP_KEY    = os.environ.get("KIS_APP_KEY", "")
KIS_APP_SECRET = os.environ.get("KIS_APP_SECRET", "")

# Notion
NOTION_TOKEN = os.environ.get("NOTION_TOKEN", "")
DATABASE_ID  = os.environ.get("NOTION_DB_ID", "21b0096e-81ff-4fe0-8d66-2a90bb2c66b1")

# Notion 속성 이름 (본인 DB와 다르면 여기만 수정)
PROP_TICKER = "티커"     # text
PROP_ASSET  = "자산군"   # select: 국내주식 / 해외주식 / ETF/펀드 / 암호화폐
PROP_NAME   = "종목명"   # title
PROP_CCY    = "통화"     # select: KRW / USD / ETC
PROP_PRICE  = "현재가"   # number  ← 이 값을 갱신

# KIS 실전투자 도메인 (모의투자는 openapivts.koreainvestment.com:29443)
KIS_BASE = "https://openapi.koreainvestment.com:9443"
# 해외주식 거래소 코드: 티커별로 순서대로 시도 (나스닥/뉴욕/아멕스)
OVERSEAS_EXCHANGES = ["NAS", "NYS", "AMS"]

NOTION_VERSION = "2022-06-28"
NOTION_HEADERS = {
    "Authorization": f"Bearer {NOTION_TOKEN}",
    "Notion-Version": NOTION_VERSION,
    "Content-Type": "application/json",
}


# ─────────────────────────────────────────────────────────────
# 2. KIS 인증 (접근토큰 발급)
# ─────────────────────────────────────────────────────────────
_kis_token = None

def kis_token():
    global _kis_token
    if _kis_token:
        return _kis_token
    url = f"{KIS_BASE}/oauth2/tokenP"
    body = {
        "grant_type": "client_credentials",
        "appkey": KIS_APP_KEY,
        "appsecret": KIS_APP_SECRET,
    }
    r = requests.post(url, json=body, timeout=30)
    r.raise_for_status()
    _kis_token = r.json()["access_token"]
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


# ─────────────────────────────────────────────────────────────
# 3. 시세 조회
# ─────────────────────────────────────────────────────────────
def kis_domestic_price(code):
    """국내주식·ETF 현재가 (원). code = 6자리 숫자."""
    url = f"{KIS_BASE}/uapi/domestic-stock/v1/quotations/inquire-price"
    params = {"fid_cond_mrkt_div_code": "J", "fid_input_iscd": code}
    r = requests.get(url, headers=kis_headers("FHKST01010100"), params=params, timeout=30)
    r.raise_for_status()
    out = r.json().get("output") or {}
    val = out.get("stck_prpr")
    return float(val) if val not in (None, "", "0") else None


def kis_overseas_price(ticker):
    """해외주식 현재가 (해당 통화). 거래소를 순서대로 시도."""
    url = f"{KIS_BASE}/uapi/overseas-price/v1/quotations/price"
    for excd in OVERSEAS_EXCHANGES:
        params = {"AUTH": "", "EXCD": excd, "SYMB": ticker}
        r = requests.get(url, headers=kis_headers("HHDFS00000300"), params=params, timeout=30)
        if r.status_code != 200:
            continue
        out = r.json().get("output") or {}
        val = out.get("last")
        if val not in (None, "", "0", "0.0000"):
            return float(val)
        time.sleep(0.2)
    return None


def upbit_price(ticker, currency):
    """암호화폐 현재가. 통화가 KRW면 원, USD면 USDT(≈달러) 기준."""
    quote = "KRW" if currency == "KRW" else "USDT"
    market = f"{quote}-{ticker.upper()}"
    r = requests.get("https://api.upbit.com/v1/ticker",
                     params={"markets": market}, timeout=30)
    if r.status_code != 200:
        return None
    data = r.json()
    if not data:
        return None
    return float(data[0]["trade_price"])


def get_price(ticker, asset, currency):
    ticker = ticker.strip()
    try:
        if asset in ("국내주식", "ETF/펀드"):
            return kis_domestic_price(ticker)
        if asset == "해외주식":
            return kis_overseas_price(ticker.upper())
        if asset == "암호화폐":
            return upbit_price(ticker, currency)
    except Exception as e:
        print(f"    (조회 오류: {e})")
    return None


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
        r = requests.post(url, headers=NOTION_HEADERS, json=body, timeout=30)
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
    r = requests.patch(url, headers=NOTION_HEADERS, json=body, timeout=30)
    r.raise_for_status()


# ─────────────────────────────────────────────────────────────
# 5. 메인
# ─────────────────────────────────────────────────────────────
def main():
    missing = [n for n, v in [("NOTION_TOKEN", NOTION_TOKEN),
                              ("KIS_APP_KEY", KIS_APP_KEY),
                              ("KIS_APP_SECRET", KIS_APP_SECRET)] if not v]
    if missing:
        sys.exit(f"설정값이 비어 있습니다: {', '.join(missing)}")

    rows = query_all_rows()
    print(f"종목 {len(rows)}개 조회\n")

    ok, fail = 0, 0
    for row in rows:
        props    = row["properties"]
        name     = read_text(props.get(PROP_NAME))
        ticker   = read_text(props.get(PROP_TICKER))
        asset    = read_select(props.get(PROP_ASSET))
        currency = read_select(props.get(PROP_CCY))

        if not ticker:
            print(f"  건너뜀: '{name}' (티커 없음)")
            continue

        price = get_price(ticker, asset, currency)
        if price is None:
            print(f"  ✗ {name} ({ticker}/{asset}) 시세 조회 실패")
            fail += 1
            continue

        try:
            update_price(row["id"], round(price, 4))
            print(f"  ✓ {name} ({ticker}) → {price:,.4g}")
            ok += 1
        except Exception as e:
            print(f"  ✗ {name} 업데이트 실패: {e}")
            fail += 1
        time.sleep(0.35)   # KIS/Notion rate limit 여유

    print(f"\n완료: 성공 {ok}, 실패 {fail}")


if __name__ == "__main__":
    main()
