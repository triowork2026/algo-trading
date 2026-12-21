import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.v1 import auth, backtesting, broker, market, paper, ops, risk, strategies, system, trading
from app.core.config import get_settings
from app.core.logging import configure_logging


async def _demo_price_feed() -> None:
    """Demo only: feed latest prices from the in-memory mock broker so manual orders can be tried locally."""
    from app.brokers.registry import get_broker
    from app.execution.prices import prices
    from decimal import Decimal
    broker = get_broker(get_settings().broker)
    while True:
        for tok, px in list(broker._prices.items()):
            prices.set(tok, Decimal(str(round(px, 2))))
        await asyncio.sleep(1)


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    task = asyncio.create_task(_demo_price_feed()) if s.is_simulated and s.demo_mode else None
    yield
    if task:
        task.cancel()


def create_app() -> FastAPI:
    configure_logging()
    get_settings().assert_production_safe()
    app = FastAPI(title="AlgoTrade Platform", version="0.1.0", lifespan=lifespan,
                  **({"docs_url": None, "redoc_url": None, "openapi_url": None} if get_settings().env == "production" else {}))
    for r in (auth.router, system.router, broker.router, strategies.builder, strategies.strategies, strategies.python, risk.router, backtesting.router, paper.router,
              trading.compliance_r, trading.instruments_r, trading.orders_r, trading.signals_r, trading.positions_r,
              trading.holdings_r, trading.trades_r, ops.reports_r, ops.system_ops_r, ops.audit_r, ops.settings_r, market.router):
        app.include_router(r, prefix="/api/v1")
    return app


app = create_app()
