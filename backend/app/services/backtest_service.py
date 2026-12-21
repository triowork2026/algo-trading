import asyncio
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal as D

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backtesting.costs import CostConfig
from app.backtesting.engine import downsample, run_backtest
from app.brokers.registry import get_broker
from app.core.config import get_settings
from app.market_data.sessions import IST, MarketCalendar
from app.models import AuditLog, BacktestRun, Instrument, Strategy, StrategyVersion, User
from app.strategies.schema import StrategyConfig

MAX_DAYS = 30


class BacktestError(Exception):
    def __init__(self, msg, status=422):
        super().__init__(msg)
        self.status = status


def _costs(p: dict) -> CostConfig:
    d = CostConfig()
    kw = {k: D(str(p[k])) for k in ("brokerage_pct", "brokerage_flat", "stt_pct_sell", "exchange_pct", "sebi_pct",
                                    "stamp_pct_buy", "gst_pct", "slippage_bps") if p.get(k) is not None}
    if p.get("brokerage_cap") is not None:
        kw["brokerage_cap"] = D(str(p["brokerage_cap"]))
    for k, v in kw.items():
        if v < 0:
            raise BacktestError(f"{k} must be >= 0")
    return CostConfig(**{**d.__dict__, **kw})


def run(db: Session, user: User, strategy_id: str, start: date, end: date, capital: D, cost_params: dict) -> BacktestRun:
    try:
        s = db.get(Strategy, uuid.UUID(strategy_id))
    except ValueError:
        s = None
    if not s:
        raise BacktestError("strategy not found", 404)
    if s.kind == "python":
        raise BacktestError("Python strategies cannot be backtested yet")
    if end < start or (end - start).days > MAX_DAYS:
        raise BacktestError(f"date range must be 0-{MAX_DAYS} days with end >= start")
    if capital <= 0:
        raise BacktestError("initial capital must be positive")
    costs = _costs(cost_params)
    v = db.get(StrategyVersion, s.current_version_id)
    cfg = StrategyConfig.model_validate(v.config)

    broker = get_broker(get_settings().broker)

    async def fetch():
        await broker.authenticate()
        info = next((i for i in await broker.get_instruments() if i.exchange == cfg.exchange and i.symbol == cfg.symbol), None)
        if info is None:
            raise BacktestError(f"instrument {cfg.exchange}:{cfg.symbol} not found at broker", 404)
        raw = await broker.get_historical_data(info.broker_token, "1m", datetime.combine(start, time(9, 15), IST),
                                               datetime.combine(end, time(15, 30), IST))
        return info, raw
    info, raw = asyncio.run(fetch())
    ins = db.scalar(select(Instrument).where(Instrument.exchange == info.exchange, Instrument.symbol == info.symbol))
    if ins is None:
        ins = Instrument(exchange=info.exchange, symbol=info.symbol, broker_token=info.broker_token, name=info.name)
        db.add(ins)
        db.flush()
    try:
        res = run_backtest(cfg, raw, MarketCalendar(), capital, costs)
    except ValueError as e:
        raise BacktestError(str(e)) from None
    metrics = dict(res.metrics, warnings=res.warnings[:50], data_source=broker.name, is_demo_data=broker.is_mock,
                   is_simulation=True,
                   trades=[{"entry_ts": t.entry_ts.isoformat(), "exit_ts": t.exit_ts.isoformat(), "qty": t.qty,
                            "entry_price": str(t.entry_price), "exit_price": str(t.exit_price), "costs": str(t.costs),
                            "pnl": str(t.pnl), "exit_reason": t.exit_reason} for t in res.trades[:2000]])
    run_ = BacktestRun(strategy_version_id=v.id, instrument_id=ins.id,
                       params={"start": start.isoformat(), "end": end.isoformat(), "capital": str(capital),
                               "costs": {k: str(x) for k, x in costs.__dict__.items() if x is not None},
                               "strategy": s.name, "version": v.version, "symbol": f"{cfg.exchange}:{cfg.symbol}"},
                       metrics=metrics, equity_curve=[[t.isoformat(), str(e)] for t, e in downsample(res.equity_curve)],
                       status="complete")
    db.add(run_)
    db.add(AuditLog(user_id=user.id, action="backtest_run", detail={"strategy_id": strategy_id}))
    db.commit()
    return run_


def serialize(r: BacktestRun, full: bool = True) -> dict:
    m = dict(r.metrics or {})
    out = {"id": str(r.id), "status": r.status, "params": r.params, "created_at": r.created_at.isoformat() if r.created_at else None,
           "summary": {k: m.get(k) for k in ("total_trades", "net_pnl", "win_rate_pct", "max_drawdown", "is_demo_data")}}
    if full:
        out.update(metrics=m, equity_curve=r.equity_curve)
    return out
