from datetime import date

import pytest

from conftest import parser, portfolio

TODAY = date(2026, 12, 18)


def test_parse_date():
    assert parser.parse_date("Jun 2, 2026") == date(2026, 6, 2)
    assert parser.parse_date("Dec 29, 2023") == date(2023, 12, 29)
    assert parser.parse_date("") is None
    assert parser.parse_date("n'importe quoi") is None


def test_read_portfolio(fixture_dir):
    raw = parser.read_portfolio(fixture_dir)
    assert len(raw.buys) == 5
    assert len(raw.sales) == 2
    assert len(raw.dividends) == 4
    assert raw.deposits == []
    assert raw.realtime.prices["AI.PA"] == 170.0
    assert raw.realtime.currencies["SAN.PA"] == "EUR"


def test_missing_folder(tmp_path):
    with pytest.raises(parser.JStockParseError):
        parser.read_portfolio(tmp_path)


def test_positions(fixture_dir):
    data = portfolio.build_portfolio(parser.read_portfolio(fixture_dir), today=TODAY)
    ai = data.positions["AI.PA"]
    assert ai.units == 20
    assert ai.cost == 2500
    assert ai.pru == pytest.approx(125.0)  # les 2 titres gratuits baissent le PRU
    assert ai.value == 3400
    assert ai.gain == 900
    assert ai.gain_percent == pytest.approx(36.0)
    assert ai.day_change_value == -40
    assert ai.dividends_total == 110
    assert ai.dividends_year == 60
    assert ai.first_purchase == date(2021, 3, 3)
    assert ai.quote_source == "jstock"


def test_summary(fixture_dir):
    data = portfolio.build_portfolio(parser.read_portfolio(fixture_dir), today=TODAY)
    s = data.summary
    assert s.value == 3400 + 7500 + 925
    assert s.cost == 2500 + 8000 + 900
    assert s.unrealized_gain == pytest.approx(900 - 500 + 25)
    assert s.realized_gain == 580
    assert s.dividends_total == 235
    assert s.dividends_year == 60
    assert s.dividends_12_months == 160  # mai 2026 + décembre 2025
    assert s.day_change_value == pytest.approx(-40 + 50)
    assert s.total_return == pytest.approx(425 + 580 + 235)
    assert s.missing_prices == []
    assert data.dividends_by_year == {2019: 25, 2025: 150, 2026: 60}


def test_live_quotes_override(fixture_dir):
    live = {"AI.PA": portfolio.Quote(price=180.0, change=1.0, change_percent=0.56, currency="EUR", source="yahoo")}
    data = portfolio.build_portfolio(parser.read_portfolio(fixture_dir), live, today=TODAY)
    assert data.positions["AI.PA"].price == 180.0
    assert data.positions["AI.PA"].quote_source == "yahoo"
    assert data.positions["SAN.PA"].quote_source == "jstock"


def test_missing_price(fixture_dir, tmp_path):
    raw = parser.read_portfolio(fixture_dir)
    raw.realtime.prices.pop("2B76.DE")
    data = portfolio.build_portfolio(raw, today=TODAY)
    assert data.summary.missing_prices == ["2B76.DE"]
    assert data.summary.value == 3400 + 7500


def test_find_portfolio_folders(fixture_dir, tmp_path):
    assert parser.find_portfolio_folders(fixture_dir) == {"portefeuille_exemple": fixture_dir}
    found = parser.find_portfolio_folders(fixture_dir.parent)
    assert list(found) == ["portefeuille_exemple"]
    assert parser.find_portfolio_folders(tmp_path) == {}


def test_sales(fixture_dir):
    data = portfolio.build_portfolio(parser.read_portfolio(fixture_dir), today=TODAY)
    assert list(data.sales) == ["SOP.PA", "ASIT.BR"]  # plus récente d'abord
    sop = data.sales["SOP.PA"]
    assert sop.purchase_value == 660 and sop.selling_value == 1340 and sop.gain == 680
    assert sop.gain_percent == pytest.approx(103.03, abs=0.01)
    assert sop.dividends_total == 25
    assert sop.still_held is False
