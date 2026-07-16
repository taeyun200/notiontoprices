"""API 응답 파싱 자체 점검. `python tests/test_parsing.py` 로 실행 (pytest도 됨)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from update_notion_prices import read_select, read_text, to_price  # noqa: E402


def test_to_price():
    assert to_price("71500") == 71500.0      # KIS는 숫자를 문자열로 준다
    assert to_price("189.4200") == 189.42
    assert to_price(97000000) == 97000000.0  # 업비트는 진짜 숫자
    assert to_price("0") is None             # 시세 없음
    assert to_price("0.0000") is None
    assert to_price("") is None
    assert to_price(None) is None
    assert to_price("N/A") is None


def test_read_text():
    assert read_text({"type": "title", "title": [{"plain_text": "삼성전자"}]}) == "삼성전자"
    assert read_text({"type": "rich_text",
                      "rich_text": [{"plain_text": "005"}, {"plain_text": "930"}]}) == "005930"
    assert read_text({"type": "rich_text", "rich_text": []}) == ""
    assert read_text({"type": "number", "number": 5}) == ""
    assert read_text(None) == ""


def test_read_select():
    assert read_select({"type": "select", "select": {"name": "국내주식"}}) == "국내주식"
    assert read_select({"type": "select", "select": None}) == ""
    assert read_select(None) == ""


if __name__ == "__main__":
    test_to_price()
    test_read_text()
    test_read_select()
    print("ok")
