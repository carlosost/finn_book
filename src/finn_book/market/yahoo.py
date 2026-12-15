"""Yahoo Finance through yfinance: unofficial, personal use only, imported on first use."""

import importlib.util
import logging
import math
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path

from finn_book.domain.positions import Split
from finn_book.market.base import QuoteError, Quotes

log = logging.getLogger(__name__)
MAX_RATIO_TERM = 100_000
RATIO_TOLERANCE = Fraction(11, 10_000_000)
INDEX_SYMBOLS = {"IBOV": "^BVSP"}


def is_available() -> bool:
    return importlib.util.find_spec("yfinance") is not None


def split_ratio(value: float) -> Fraction:
    """The exact ratio behind a float: an inexact one would floor share counts wrongly."""
    exact = Fraction(str(value))
    candidates = [exact.limit_denominator(1000)]
    if exact < 1:
        candidates.append(Fraction(1, max(1, round(1 / exact))))
    candidates.append(exact.limit_denominator(MAX_RATIO_TERM))
    for ratio in candidates:
        representable = 0 < ratio.numerator <= MAX_RATIO_TERM and ratio.denominator <= MAX_RATIO_TERM
        if representable and abs(ratio - exact) <= exact * RATIO_TOLERANCE:
            return ratio
    raise QuoteError("A fonte informou um desdobramento que não sei representar. Nada foi alterado.")


class YahooProvider:
    name = "Yahoo Finance"

    def __init__(self, cache_dir: Path) -> None:
        self._cache_dir = cache_dir

    def fetch(self, ticker: str, *, is_index: bool, start: date, end: date) -> Quotes:
        try:
            import yfinance
        except ImportError as error:
            raise QuoteError("O complemento de cotações não está instalado.") from error

        symbol = INDEX_SYMBOLS[ticker] if is_index else f"{ticker}.SA"
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            yfinance.set_tz_cache_location(str(self._cache_dir))
            frame = yfinance.Ticker(symbol).history(
                start=start.isoformat(),
                end=(end + timedelta(days=1)).isoformat(),
                auto_adjust=False,
                actions=True,
                timeout=15,
            )
        except Exception as error:  # third-party boundary: any failure means "no quotes"
            log.warning("quote fetch failed for %s: %s", symbol, error)
            raise QuoteError("Não foi possível obter cotações. Verifique a conexão.") from error

        if frame is None or frame.empty or "Close" not in frame:
            raise QuoteError("Nenhuma cotação encontrada para este ticker.")
        days = [stamp.date() for stamp in frame.index]
        closes = [
            (day, Fraction(str(float(close))))
            for day, close in zip(days, frame["Close"], strict=True)
            if math.isfinite(close) and close > 0
        ]
        splits = []
        if "Stock Splits" in frame:
            for day, value in zip(days, frame["Stock Splits"], strict=True):
                if math.isfinite(value) and value > 0:
                    ratio = split_ratio(float(value))
                    if ratio != 1:
                        splits.append(Split(day, ratio.numerator, ratio.denominator))
        return Quotes(closes, splits)
