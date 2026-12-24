"""Lecture des fichiers d'un portefeuille JStock (version PC).

JStock enregistre chaque portefeuille dans un dossier
``~/.jstock/<version>/<pays>/portfolios/<nom>/`` contenant :

* ``buyportfolio.csv``      : lignes d'achat encore détenues
* ``sellportfolio.csv``     : ventes réalisées
* ``dividendsummary.csv``   : dividendes perçus
* ``depositsummary.csv``    : dépôts et retraits d'espèces
* ``portfolio-real-time-info.json`` : derniers cours connus par JStock

Ce module ne dépend pas de Home Assistant, pour pouvoir être testé seul.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

BUY_FILE = "buyportfolio.csv"
SELL_FILE = "sellportfolio.csv"
DIVIDEND_FILE = "dividendsummary.csv"
DEPOSIT_FILE = "depositsummary.csv"
REALTIME_FILE = "portfolio-real-time-info.json"

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


class JStockParseError(Exception):
    """Fichier JStock absent ou illisible."""


def parse_date(text: str) -> date | None:
    """Lit une date JStock du type ``Jun 2, 2026``.

    Le format anglais est analysé à la main, pour ne pas dépendre de la
    langue du système.
    """
    text = (text or "").strip()
    if not text:
        return None
    try:
        month_part, rest = text.split(" ", 1)
        day_part, year_part = rest.split(",", 1)
        return date(int(year_part.strip()), _MONTHS[month_part[:3].lower()], int(day_part))
    except (ValueError, KeyError):
        return None


def _num(value: str | None) -> float:
    if value is None:
        return 0.0
    value = value.strip()
    if not value:
        return 0.0
    try:
        return float(value)
    except ValueError:
        return 0.0


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [row for row in csv.DictReader(handle) if any((v or "").strip() for v in row.values())]


@dataclass
class BuyLot:
    code: str
    symbol: str
    date: date | None
    units: float
    purchase_price: float
    net_purchase_value: float


@dataclass
class Sale:
    code: str
    symbol: str
    date: date | None
    units: float
    net_gain: float
    purchase_value: float = 0.0
    net_selling_value: float = 0.0
    purchase_date: date | None = None
    purchase_price: float = 0.0
    selling_price: float = 0.0


@dataclass
class Dividend:
    code: str
    symbol: str
    date: date | None
    amount: float


@dataclass
class Deposit:
    date: date | None
    amount: float


@dataclass
class RealTimeInfo:
    prices: dict[str, float] = field(default_factory=dict)
    changes: dict[str, float] = field(default_factory=dict)
    change_percents: dict[str, float] = field(default_factory=dict)
    currencies: dict[str, str] = field(default_factory=dict)
    timestamp_ms: int | None = None


@dataclass
class RawPortfolio:
    buys: list[BuyLot]
    sales: list[Sale]
    dividends: list[Dividend]
    deposits: list[Deposit]
    realtime: RealTimeInfo
    files_updated: datetime | None = None  # date de modification du fichier le plus récent


def _pairs(raw: list) -> dict:
    """JStock enregistre ses tables sous forme ``[[{"code": X}, valeur], ...]``."""
    result = {}
    for item in raw or []:
        try:
            key, value = item
            result[key["code"]] = value
        except (TypeError, ValueError, KeyError):
            continue
    return result


def read_realtime(path: Path) -> RealTimeInfo:
    if not path.exists():
        return RealTimeInfo()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return RealTimeInfo()
    currencies = {
        code: (value or {}).get("currency")
        for code, value in _pairs(data.get("currencies")).items()
        if isinstance(value, dict)
    }
    return RealTimeInfo(
        prices={k: float(v) for k, v in _pairs(data.get("stockPrices")).items()},
        changes={k: float(v) for k, v in _pairs(data.get("changePrices")).items()},
        change_percents={k: float(v) for k, v in _pairs(data.get("changePricePercentages")).items()},
        currencies={k: v for k, v in currencies.items() if v},
        timestamp_ms=data.get("stockPricesTimestamp") or None,
    )


def read_portfolio(folder: str | Path) -> RawPortfolio:
    """Lit tous les fichiers d'un dossier de portefeuille JStock."""
    folder = Path(folder)
    if not (folder / BUY_FILE).exists():
        raise JStockParseError(f"{BUY_FILE} introuvable dans {folder}")

    buys = [
        BuyLot(
            code=row.get("Code", "").strip(),
            symbol=row.get("Symbol", "").strip(),
            date=parse_date(row.get("Date", "")),
            units=_num(row.get("Units")),
            purchase_price=_num(row.get("Purchase Price")),
            net_purchase_value=_num(row.get("Net Purchase Value") or row.get("Purchase Value")),
        )
        for row in _read_csv(folder / BUY_FILE)
        if row.get("Code", "").strip()
    ]
    sales = [
        Sale(
            code=row.get("Code", "").strip(),
            symbol=row.get("Symbol", "").strip(),
            date=parse_date(row.get("Date", "")),
            units=_num(row.get("Units")),
            net_gain=_num(row.get("Net Gain/Loss Value") or row.get("Gain/Loss Value")),
            purchase_value=_num(row.get("Purchase Value")),
            net_selling_value=_num(row.get("Net Selling Value") or row.get("Selling Value")),
            purchase_date=parse_date(row.get("Purchase Date", "")),
            purchase_price=_num(row.get("Purchase Price")),
            selling_price=_num(row.get("Selling Price")),
        )
        for row in _read_csv(folder / SELL_FILE)
        if row.get("Code", "").strip()
    ]
    dividends = [
        Dividend(
            code=row.get("Code", "").strip(),
            symbol=row.get("Symbol", "").strip(),
            date=parse_date(row.get("Date", "")),
            amount=_num(row.get("Dividend")),
        )
        for row in _read_csv(folder / DIVIDEND_FILE)
        if row.get("Code", "").strip()
    ]
    deposits = [
        Deposit(date=parse_date(row.get("Date", "")), amount=_num(row.get("Cash")))
        for row in _read_csv(folder / DEPOSIT_FILE)
    ]
    mtimes = [
        (folder / name).stat().st_mtime
        for name in (BUY_FILE, SELL_FILE, DIVIDEND_FILE, DEPOSIT_FILE, REALTIME_FILE)
        if (folder / name).exists()
    ]
    return RawPortfolio(
        files_updated=datetime.fromtimestamp(max(mtimes), tz=timezone.utc) if mtimes else None,
        buys=buys,
        sales=sales,
        dividends=dividends,
        deposits=deposits,
        realtime=read_realtime(folder / REALTIME_FILE),
    )


def find_portfolio_folders(base: str | Path) -> dict[str, Path]:
    """Renvoie les dossiers de portefeuille trouvés sous ``base`` (nom -> chemin).

    ``base`` peut être le dossier d'un portefeuille, un dossier ``portfolios``
    ou un dossier plus haut (jusqu'à 4 niveaux).
    """
    base = Path(base)
    if (base / BUY_FILE).exists():
        return {base.name: base}
    found: dict[str, Path] = {}
    if not base.is_dir():
        return found
    for buy in sorted(base.glob("**/" + BUY_FILE)):
        if len(buy.relative_to(base).parts) > 5:
            continue
        folder = buy.parent
        name = folder.name
        if name in found:
            name = str(folder.relative_to(base))
        found[name] = folder
    return found
