"""Indicators on pandas Series of COMPLETE candles. Warm-up values are NaN (never guessed).
EMA is seeded with the SMA of the first `period` values; RSI uses Wilder smoothing; MACD is 12/26/9."""
import numpy as np
import pandas as pd

MACD_FAST, MACD_SLOW, MACD_SIGNAL = 12, 26, 9


def sma(s: pd.Series, period: int) -> pd.Series:
    return s.rolling(period, min_periods=period).mean()


def ema(s: pd.Series, period: int) -> pd.Series:
    out = np.full(len(s), np.nan)
    vals = s.to_numpy(dtype=float)
    ok = np.flatnonzero(~np.isnan(vals))
    if len(ok) >= period:
        first = ok[0]
        a = 2.0 / (period + 1)
        i0 = first + period - 1
        out[i0] = vals[first:i0 + 1].mean()
        for i in range(i0 + 1, len(vals)):
            out[i] = a * vals[i] + (1 - a) * out[i - 1]
    return pd.Series(out, index=s.index)


def rsi(s: pd.Series, period: int) -> pd.Series:
    out = np.full(len(s), np.nan)
    v = s.to_numpy(dtype=float)
    if len(v) > period:
        d = np.diff(v)
        g, l = np.where(d > 0, d, 0.0), np.where(d < 0, -d, 0.0)
        ag, al = g[:period].mean(), l[:period].mean()
        for i in range(period, len(v)):
            if i > period:
                ag = (ag * (period - 1) + g[i - 1]) / period
                al = (al * (period - 1) + l[i - 1]) / period
            out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1 + ag / al)
    return pd.Series(out, index=s.index)


def macd(s: pd.Series) -> tuple[pd.Series, pd.Series, pd.Series]:
    line = ema(s, MACD_FAST) - ema(s, MACD_SLOW)
    signal = ema(line, MACD_SIGNAL)
    return line, signal, line - signal


PRICE_FIELDS = ("open", "high", "low", "close", "volume")
PERIOD_INDICATORS = ("ema", "sma", "rsi")
FIXED_INDICATORS = ("macd", "macd_signal", "macd_hist")


def compute(name: str, df: pd.DataFrame, period: int | None) -> pd.Series:
    if name in PRICE_FIELDS:
        return df[name].astype(float)
    close = df["close"].astype(float)
    if name == "ema":
        return ema(close, period)
    if name == "sma":
        return sma(close, period)
    if name == "rsi":
        return rsi(close, period)
    line, sig, hist = macd(close)
    return {"macd": line, "macd_signal": sig, "macd_hist": hist}[name]
