"""Reconstitution de la valeur quotidienne du portefeuille (sans Home Assistant).

Pour chaque jour depuis le premier achat :
  valeur = somme, pour chaque action détenue ce jour-là, de quantité × cours de clôture.

* Les quantités viennent des achats encore détenus (``buyportfolio.csv``) et des
  lots vendus (``sellportfolio.csv`` : date et prix d'achat, date et prix de vente).
* Les cours viennent de Yahoo Finance. Un jour sans cotation (week-end, férié)
  reprend la dernière clôture connue.
* Pour une action sans historique Yahoo (radiée, rachetée...), le cours est
  approximé par une droite entre les prix connus : prix d'achat, prix de vente
  et, pour une ligne encore détenue, le cours actuel.
"""

from __future__ import annotations

import bisect
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from typing import Any

import aiohttp

from .jstock_parser import RawPortfolio

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
HEADERS = {"User-Agent": "Mozilla/5.0 (Home Assistant JStock integration)"}
TIMEOUT = aiohttp.ClientTimeout(total=60)


@dataclass
class Holding:
    code: str
    units: float
    start: date  # détenu à partir de ce jour (inclus)
    end: date | None  # vendu ce jour-là (exclu) ; None = encore détenu
    buy_price: float
    sell_price: float | None


def holdings(raw: RawPortfolio) -> list[Holding]:
    """Tous les lots, détenus ou vendus, avec leur période de détention."""
    result = [
        Holding(lot.code, lot.units, lot.date, None, lot.purchase_price, None)
        for lot in raw.buys
        if lot.date and lot.units
    ]
    result += [
        Holding(s.code, s.units, s.purchase_date, s.date, s.purchase_price, s.selling_price)
        for s in raw.sales
        if s.purchase_date and s.date and s.units
    ]
    return result


def transactions_hash(raw: RawPortfolio) -> str:
    """Empreinte des opérations : si elle change, tout l'historique est recalculé."""
    items = sorted(
        (h.code, h.units, h.start.isoformat(), h.end.isoformat() if h.end else "", h.buy_price, h.sell_price or 0)
        for h in holdings(raw)
    )
    return hashlib.sha256(json.dumps(items).encode()).hexdigest()[:16]


def needed_ranges(raw: RawPortfolio, today: date) -> dict[str, tuple[date, date]]:
    """Pour chaque action, la période dont on a besoin des cours."""
    ranges: dict[str, tuple[date, date]] = {}
    for h in holdings(raw):
        end = h.end or today
        start0, end0 = ranges.get(h.code, (h.start, end))
        ranges[h.code] = (min(start0, h.start), max(end0, end))
    return ranges


def closes_from_chart(payload: dict[str, Any]) -> dict[str, float]:
    """Extrait {date ISO: clôture} d'une réponse Yahoo ``chart``."""
    try:
        result = payload["chart"]["result"][0]
        stamps = result.get("timestamp") or []
        closes = result["indicators"]["quote"][0].get("close") or []
        offset = int(result.get("meta", {}).get("gmtoffset") or 0)
    except (KeyError, IndexError, TypeError):
        return {}
    out = {}
    for ts, close in zip(stamps, closes):
        if close is None:
            continue
        day = datetime.fromtimestamp(ts + offset, tz=timezone.utc).date()
        out[day.isoformat()] = round(float(close), 4)
    return out


async def fetch_closes(
    session: aiohttp.ClientSession, code: str, start: date, end: date
) -> dict[str, float] | None:
    """Clôtures quotidiennes Yahoo entre deux dates. None si Yahoo ne connaît pas l'action."""
    params = {
        "period1": str(int(datetime(start.year, start.month, start.day, tzinfo=timezone.utc).timestamp())),
        "period2": str(int(datetime(end.year, end.month, end.day, tzinfo=timezone.utc).timestamp()) + 86400),
        "interval": "1d",
        "events": "history",
    }
    async with session.get(CHART_URL.format(symbol=code), params=params, headers=HEADERS, timeout=TIMEOUT) as resp:
        if resp.status == 404:
            return None
        if resp.status != 200:
            raise aiohttp.ClientError(f"HTTP {resp.status}")
        return closes_from_chart(await resp.json(content_type=None))


class PriceSeries:
    """Cours d'une action pour n'importe quel jour."""

    def __init__(self, closes: dict[str, float], anchors: list[tuple[date, float]]) -> None:
        self.days = sorted(date.fromisoformat(d) for d in closes)
        self.values = [closes[d.isoformat()] for d in self.days]
        merged: dict[date, list[float]] = defaultdict(list)
        for day, price in anchors:
            if price:
                merged[day].append(price)
        self.anchor_days = sorted(merged)
        self.anchor_values = [sum(merged[d]) / len(merged[d]) for d in self.anchor_days]

    @property
    def approximated(self) -> bool:
        return not self.days

    def price(self, day: date) -> float | None:
        if self.days:
            i = bisect.bisect_right(self.days, day) - 1
            # Avant la première cotation connue : première cotation.
            return self.values[max(i, 0)]
        return self._interpolate(day)

    def _interpolate(self, day: date) -> float | None:
        if not self.anchor_days:
            return None
        i = bisect.bisect_right(self.anchor_days, day)
        if i == 0:
            return self.anchor_values[0]
        if i == len(self.anchor_days):
            return self.anchor_values[-1]
        d0, d1 = self.anchor_days[i - 1], self.anchor_days[i]
        v0, v1 = self.anchor_values[i - 1], self.anchor_values[i]
        return v0 + (v1 - v0) * (day - d0).days / (d1 - d0).days


def build_series(
    raw: RawPortfolio,
    closes: dict[str, dict[str, float]],
    current_prices: dict[str, float],
    today: date,
) -> tuple[list[tuple[date, float]], list[str]]:
    """Valeur du portefeuille pour chaque jour. Renvoie aussi les actions approximées."""
    lots = holdings(raw)
    if not lots:
        return [], []
    anchors: dict[str, list[tuple[date, float]]] = defaultdict(list)
    for h in lots:
        anchors[h.code].append((h.start, h.buy_price))
        if h.end and h.sell_price:
            anchors[h.code].append((h.end, h.sell_price))
        elif h.end is None and current_prices.get(h.code):
            anchors[h.code].append((today, current_prices[h.code]))
    series = {code: PriceSeries(closes.get(code, {}), anchors[code]) for code in anchors}

    # Variations de quantité jour par jour
    deltas: dict[date, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for h in lots:
        deltas[h.start][h.code] += h.units
        if h.end:
            deltas[h.end][h.code] -= h.units

    units: dict[str, float] = defaultdict(float)
    points = []
    day = min(h.start for h in lots)
    while day <= today:
        for code, delta in deltas.get(day, {}).items():
            units[code] += delta
        value = 0.0
        for code, qty in units.items():
            if qty > 1e-9:
                price = series[code].price(day)
                if price is not None:
                    value += qty * price
        points.append((day, round(value, 2)))
        day += timedelta(days=1)
    approximated = sorted(code for code, s in series.items() if s.approximated)
    return points, approximated
