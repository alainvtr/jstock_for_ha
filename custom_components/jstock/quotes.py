"""Récupération des cours en direct sur Yahoo Finance."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from .portfolio import Quote

_LOGGER = logging.getLogger(__name__)

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
HEADERS = {"User-Agent": "Mozilla/5.0 (Home Assistant JStock integration)"}
TIMEOUT = aiohttp.ClientTimeout(total=20)
MAX_PARALLEL = 4


def quote_from_chart(payload: dict[str, Any]) -> Quote | None:
    """Extrait le cours et la variation du jour d'une réponse ``chart``."""
    try:
        meta = payload["chart"]["result"][0]["meta"]
    except (KeyError, IndexError, TypeError):
        return None
    price = meta.get("regularMarketPrice")
    if price is None:
        return None
    previous = meta.get("previousClose") or meta.get("chartPreviousClose")
    change = change_percent = None
    if previous:
        change = price - previous
        change_percent = change / previous * 100
    return Quote(
        price=float(price),
        change=change,
        change_percent=change_percent,
        currency=meta.get("currency"),
        source="yahoo",
    )


async def fetch_quotes(session: aiohttp.ClientSession, codes: list[str]) -> dict[str, Quote]:
    """Interroge Yahoo pour chaque code. Les échecs sont ignorés (repli sur JStock)."""
    semaphore = asyncio.Semaphore(MAX_PARALLEL)

    async def one(code: str) -> tuple[str, Quote | None]:
        async with semaphore:
            try:
                async with session.get(
                    CHART_URL.format(symbol=code),
                    params={"range": "1d", "interval": "1d"},
                    headers=HEADERS,
                    timeout=TIMEOUT,
                ) as resp:
                    if resp.status != 200:
                        _LOGGER.debug("Yahoo a répondu %s pour %s", resp.status, code)
                        return code, None
                    return code, quote_from_chart(await resp.json(content_type=None))
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
                _LOGGER.debug("Cours Yahoo indisponible pour %s : %s", code, err)
                return code, None

    results = await asyncio.gather(*(one(code) for code in codes))
    return {code: quote for code, quote in results if quote is not None}
