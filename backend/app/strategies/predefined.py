"""Predefined strategies are factories producing the same normalized config as the visual builder."""
from app.strategies.schema import StrategyConfig

PREDEFINED = {
    "ema_crossover": {"label": "EMA Crossover", "params": {"fast": 9, "slow": 21, "timeframe": "15m"}},
    "rsi": {"label": "RSI", "params": {"period": 14, "oversold": 30, "overbought": 70, "timeframe": "15m"}},
    "macd": {"label": "MACD", "params": {"timeframe": "15m"}},
}


def _ind(name, tf, period=None):
    d = {"type": "indicator", "name": name, "timeframe": tf}
    if period:
        d["period"] = period
    return d


def _cond(l, op, r):
    return {"left": l, "operator": op, "right": r}


def _val(v):
    return {"type": "value", "value": v}


def build(key: str, exchange: str, symbol: str, sizing: dict, params: dict | None = None,
          stop_loss_pct=None, target_pct=None, execution_mode="paper", trailing_stop_pct=None) -> StrategyConfig:
    if key not in PREDEFINED:
        raise ValueError(f"unknown predefined strategy {key!r}")
    p = {**PREDEFINED[key]["params"], **(params or {})}
    tf = p["timeframe"]
    if key == "ema_crossover":
        e, x = (_cond(_ind("ema", tf, p["fast"]), "crosses_above", _ind("ema", tf, p["slow"])),
                _cond(_ind("ema", tf, p["fast"]), "crosses_below", _ind("ema", tf, p["slow"])))
    elif key == "rsi":
        e, x = (_cond(_ind("rsi", tf, p["period"]), "crosses_above", _val(p["oversold"])),
                _cond(_ind("rsi", tf, p["period"]), "crosses_above", _val(p["overbought"])))
    else:
        e, x = (_cond(_ind("macd", tf), "crosses_above", _ind("macd_signal", tf)),
                _cond(_ind("macd", tf), "crosses_below", _ind("macd_signal", tf)))
    return StrategyConfig.model_validate({
        "kind": "predefined", "predefined": key, "name": f"{PREDEFINED[key]['label']} {symbol} {tf}",
        "exchange": exchange, "symbol": symbol, "execution_mode": execution_mode,
        "entry": {"op": "AND", "conditions": [e]}, "exit": {"op": "AND", "conditions": [x]},
        "position_sizing": sizing, "stop_loss_pct": stop_loss_pct, "target_pct": target_pct, "trailing_stop_pct": trailing_stop_pct})
