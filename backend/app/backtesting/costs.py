"""Transaction-cost model. DEFAULTS ARE ILLUSTRATIVE ONLY: statutory charges and brokerage change and differ by
broker/segment. Verify against the broker's contract note and current exchange/government notifications, then
override via CostConfig. The backtest reports costs separately so results can be re-read under other assumptions."""
from dataclasses import dataclass
from decimal import Decimal as D


@dataclass(frozen=True)
class CostConfig:
    brokerage_pct: D = D("0")            # % of turnover per order
    brokerage_flat: D = D("0")           # flat per executed order
    brokerage_cap: D | None = None       # cap per order (None = no cap)
    stt_pct_sell: D = D("0.1")           # securities transaction tax, % of sell turnover (delivery-style)
    exchange_pct: D = D("0.00325")       # exchange transaction charge, % of turnover (both sides)
    sebi_pct: D = D("0.0001")            # SEBI turnover fee, % (both sides)
    stamp_pct_buy: D = D("0.015")        # stamp duty, % of buy turnover
    gst_pct: D = D("18")                 # GST on (brokerage + exchange + sebi)
    slippage_bps: D = D("5")             # adverse price impact per fill, basis points


def order_cost(cfg: CostConfig, side: str, qty: int, price: D) -> D:
    turnover = price * qty
    brokerage = turnover * cfg.brokerage_pct / 100 + cfg.brokerage_flat
    if cfg.brokerage_cap is not None:
        brokerage = min(brokerage, cfg.brokerage_cap)
    exch = turnover * cfg.exchange_pct / 100
    sebi = turnover * cfg.sebi_pct / 100
    gst = (brokerage + exch + sebi) * cfg.gst_pct / 100
    stt = turnover * cfg.stt_pct_sell / 100 if side == "SELL" else D(0)
    stamp = turnover * cfg.stamp_pct_buy / 100 if side == "BUY" else D(0)
    return brokerage + exch + sebi + gst + stt + stamp


def slipped(cfg: CostConfig, side: str, price: D) -> D:
    """Adverse fill: buys fill higher, sells lower."""
    f = cfg.slippage_bps / 10000
    return price * (1 + f) if side == "BUY" else price * (1 - f)
