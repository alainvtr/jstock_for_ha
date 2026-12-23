"""Calculs de synthèse du portefeuille (sans dépendance à Home Assistant)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from .jstock_parser import RawPortfolio


@dataclass
class Quote:
    """Cours d'une valeur à un instant donné."""

    price: float
    change: float | None = None  # variation du jour, par titre
    change_percent: float | None = None
    currency: str | None = None
    source: str = "jstock"


@dataclass
class Position:
    code: str
    name: str
    units: float
    cost: float  # prix de revient total (net de frais)
    price: float | None
    currency: str | None
    quote_source: str | None
    day_change: float | None
    day_change_percent: float | None
    dividends_total: float
    dividends_year: float
    realized_gain: float
    first_purchase: date | None
    lots: int

    @property
    def pru(self) -> float | None:
        return self.cost / self.units if self.units else None

    @property
    def value(self) -> float | None:
        return None if self.price is None else self.units * self.price

    @property
    def gain(self) -> float | None:
        return None if self.value is None else self.value - self.cost

    @property
    def gain_percent(self) -> float | None:
        if self.gain is None or not self.cost:
            return None
        return self.gain / self.cost * 100

    @property
    def day_change_value(self) -> float | None:
        return None if self.day_change is None else self.units * self.day_change


@dataclass
class ClosedTrade:
    """Ventes cumulées d'une valeur (encore détenue ou non)."""

    code: str
    name: str
    units: float
    purchase_value: float
    selling_value: float
    gain: float
    last_sale: date | None
    dividends_total: float
    still_held: bool

    @property
    def gain_percent(self) -> float | None:
        return self.gain / self.purchase_value * 100 if self.purchase_value else None


@dataclass
class Summary:
    value: float
    cost: float
    unrealized_gain: float
    unrealized_gain_percent: float | None
    day_change_value: float
    day_change_percent: float | None
    realized_gain: float
    dividends_total: float
    dividends_year: float
    dividends_12_months: float
    cash: float
    total_return: float
    positions_count: int
    missing_prices: list[str] = field(default_factory=list)


@dataclass
class PortfolioData:
    positions: dict[str, Position]
    summary: Summary
    dividends_by_year: dict[int, float]
    sales: dict[str, ClosedTrade] = field(default_factory=dict)
    files_updated: datetime | None = None
    last_operation: date | None = None  # achat, vente ou dividende le plus récent


def _jstock_quotes(raw: RawPortfolio) -> dict[str, Quote]:
    rt = raw.realtime
    return {
        code: Quote(
            price=price,
            change=rt.changes.get(code),
            change_percent=rt.change_percents.get(code),
            currency=rt.currencies.get(code),
            source="jstock",
        )
        for code, price in rt.prices.items()
    }


def build_portfolio(
    raw: RawPortfolio,
    live_quotes: dict[str, Quote] | None = None,
    today: date | None = None,
) -> PortfolioData:
    """Agrège les lots d'achat par valeur et calcule la synthèse.

    Les cours en direct (``live_quotes``) priment sur ceux enregistrés par
    JStock, qui servent de repli.
    """
    today = today or date.today()
    quotes = _jstock_quotes(raw)
    quotes.update(live_quotes or {})

    dividends_by_code: dict[str, float] = defaultdict(float)
    dividends_year_by_code: dict[str, float] = defaultdict(float)
    dividends_by_year: dict[int, float] = defaultdict(float)
    dividends_12m = 0.0
    one_year_ago = today - timedelta(days=365)
    for div in raw.dividends:
        dividends_by_code[div.code] += div.amount
        if div.date:
            dividends_by_year[div.date.year] += div.amount
            if div.date.year == today.year:
                dividends_year_by_code[div.code] += div.amount
            if div.date > one_year_ago:
                dividends_12m += div.amount

    realized_by_code: dict[str, float] = defaultdict(float)
    for sale in raw.sales:
        realized_by_code[sale.code] += sale.net_gain

    grouped: dict[str, list] = defaultdict(list)
    for lot in raw.buys:
        grouped[lot.code].append(lot)

    positions: dict[str, Position] = {}
    for code, lots in grouped.items():
        quote = quotes.get(code)
        dates = [lot.date for lot in lots if lot.date]
        positions[code] = Position(
            code=code,
            name=lots[0].symbol or code,
            units=sum(lot.units for lot in lots),
            cost=sum(lot.net_purchase_value for lot in lots),
            price=quote.price if quote else None,
            currency=(quote.currency if quote else None) or raw.realtime.currencies.get(code),
            quote_source=quote.source if quote else None,
            day_change=quote.change if quote else None,
            day_change_percent=quote.change_percent if quote else None,
            dividends_total=dividends_by_code.get(code, 0.0),
            dividends_year=dividends_year_by_code.get(code, 0.0),
            realized_gain=realized_by_code.get(code, 0.0),
            first_purchase=min(dates) if dates else None,
            lots=len(lots),
        )

    priced = [p for p in positions.values() if p.value is not None]
    value = sum(p.value for p in priced)
    cost_priced = sum(p.cost for p in priced)
    unrealized = value - cost_priced
    day_change_value = sum(p.day_change_value or 0.0 for p in priced)
    previous_value = value - day_change_value
    realized = sum(s.net_gain for s in raw.sales)
    dividends_total = sum(d.amount for d in raw.dividends)

    summary = Summary(
        value=value,
        cost=sum(p.cost for p in positions.values()),
        unrealized_gain=unrealized,
        unrealized_gain_percent=(unrealized / cost_priced * 100) if cost_priced else None,
        day_change_value=day_change_value,
        day_change_percent=(day_change_value / previous_value * 100) if previous_value else None,
        realized_gain=realized,
        dividends_total=dividends_total,
        dividends_year=dividends_by_year.get(today.year, 0.0),
        dividends_12_months=dividends_12m,
        cash=sum(d.amount for d in raw.deposits),
        total_return=unrealized + realized + dividends_total,
        positions_count=len(positions),
        missing_prices=sorted(code for code, p in positions.items() if p.price is None),
    )
    sales_by_code: dict[str, list] = defaultdict(list)
    for sale in raw.sales:
        sales_by_code[sale.code].append(sale)
    sales = {}
    for code, items in sales_by_code.items():
        dates = [x.date for x in items if x.date]
        sales[code] = ClosedTrade(
            code=code,
            name=items[0].symbol or code,
            units=sum(x.units for x in items),
            purchase_value=sum(x.purchase_value for x in items),
            selling_value=sum(x.net_selling_value for x in items),
            gain=sum(x.net_gain for x in items),
            last_sale=max(dates) if dates else None,
            dividends_total=dividends_by_code.get(code, 0.0),
            still_held=code in positions,
        )

    op_dates = [x.date for x in (*raw.buys, *raw.sales, *raw.dividends) if x.date]
    return PortfolioData(
        files_updated=raw.files_updated,
        last_operation=max(op_dates) if op_dates else None,
        sales=dict(sorted(sales.items(), key=lambda kv: kv[1].last_sale or date.min, reverse=True)),
        positions=positions,
        summary=summary,
        dividends_by_year=dict(sorted(dividends_by_year.items())),
    )
