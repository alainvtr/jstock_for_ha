"""Reconstitution de la valeur historique (module pur)."""

import importlib
from datetime import date

from conftest import PKG, parser

history = importlib.import_module(f"{PKG}.history")


def test_sale_has_purchase_info(fixture_dir):
    raw = parser.read_portfolio(fixture_dir)
    sop = next(s for s in raw.sales if s.code == "SOP.PA")
    assert sop.purchase_date == date(2014, 9, 30)
    assert sop.purchase_price == 66.0
    assert sop.selling_price == 134.0


def test_series_with_interpolation(fixture_dir):
    raw = parser.read_portfolio(fixture_dir)
    today = date(2026, 12, 18)
    points, approx = history.build_series(raw, {}, {}, today)
    values = dict(points)
    assert points[0][0] == date(2014, 9, 30)
    assert points[-1][0] == today
    # Premier jour : 10 SOP.PA au prix d'achat
    assert values[date(2014, 9, 30)] == 660.0
    # Le jour de la vente, la ligne n'est plus comptée
    assert values[date(2020, 3, 6)] < values[date(2020, 3, 5)] or values[date(2020, 3, 6)] == 0
    # A mi-chemin entre achat (66) et vente (134), le cours approximé est intermédiaire
    mid = date(2017, 6, 1)
    assert 66 * 10 < values[mid] < 134 * 10
    assert "SOP.PA" in approx


def test_series_uses_yahoo_closes_and_carries_forward(fixture_dir):
    raw = parser.read_portfolio(fixture_dir)
    closes = {"SOP.PA": {"2015-01-02": 70.0, "2015-01-05": 72.0}}
    points, approx = history.build_series(raw, closes, {}, date(2015, 1, 6))
    values = dict(points)
    assert values[date(2015, 1, 2)] == 700.0
    assert values[date(2015, 1, 3)] == 700.0  # samedi : dernière clôture connue
    assert values[date(2015, 1, 6)] == 720.0
    assert "SOP.PA" not in approx


def test_closes_from_chart():
    payload = {
        "chart": {
            "result": [
                {
                    "meta": {"gmtoffset": 3600},
                    "timestamp": [1735804800, 1735891200, 1735977600],
                    "indicators": {"quote": [{"close": [10.0, None, 11.5]}]},
                }
            ]
        }
    }
    assert history.closes_from_chart(payload) == {"2025-01-02": 10.0, "2025-01-04": 11.5}
    assert history.closes_from_chart({}) == {}


def test_hash_and_ranges(fixture_dir):
    raw = parser.read_portfolio(fixture_dir)
    h1 = history.transactions_hash(raw)
    assert h1 == history.transactions_hash(parser.read_portfolio(fixture_dir))
    raw.buys[0].units += 1
    assert history.transactions_hash(raw) != h1
    ranges = history.needed_ranges(raw, date(2026, 12, 18))
    assert ranges["SOP.PA"] == (date(2014, 9, 30), date(2020, 3, 6))
    assert ranges["AI.PA"][1] == date(2026, 12, 18)
