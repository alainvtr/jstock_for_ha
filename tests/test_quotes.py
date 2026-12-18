import importlib

import pytest

from conftest import PKG

quotes = importlib.import_module(f"{PKG}.quotes")


def test_quote_from_chart():
    payload = {"chart": {"result": [{"meta": {
        "currency": "EUR", "regularMarketPrice": 171.78, "chartPreviousClose": 172.38,
    }}]}}
    quote = quotes.quote_from_chart(payload)
    assert quote.price == 171.78
    assert quote.change == pytest.approx(-0.6)
    assert quote.change_percent == pytest.approx(-0.348, abs=1e-3)
    assert quote.currency == "EUR"
    assert quote.source == "yahoo"


def test_quote_from_chart_error():
    assert quotes.quote_from_chart({"chart": {"result": None, "error": {"code": "Not Found"}}}) is None
    assert quotes.quote_from_chart({}) is None
