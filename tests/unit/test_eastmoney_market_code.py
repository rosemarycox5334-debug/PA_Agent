"""沪/深市场码归属：5 开头为沪市基金，15/16/18 开头仍属深市。"""
from pa_agent.data.eastmoney_client import stock_market_code, stock_secid


def test_shanghai_codes_are_shanghai() -> None:
    for code in ("600519", "688981", "900901", "510300", "515120", "588000", "562500"):
        assert stock_market_code(code) == 1, code


def test_shenzhen_codes_are_shenzhen() -> None:
    for code in ("000001", "002594", "300750", "159919", "160105", "184801", "200011"):
        assert stock_market_code(code) == 0, code


def test_secid_prefix_matches_market() -> None:
    assert stock_secid("515120") == "1.515120"
    assert stock_secid("588000") == "1.588000"
    assert stock_secid("159919") == "0.159919"
    assert stock_secid("600519") == "1.600519"
    assert stock_secid("000001") == "0.000001"
