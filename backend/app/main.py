from fastapi import FastAPI

from app.api.v1 import auth, backtesting, broker, paper, risk, strategies, system
from app.core.config import get_settings
from app.core.logging import configure_logging


def create_app() -> FastAPI:
    configure_logging()
    get_settings().assert_production_safe()
    app = FastAPI(title="AlgoTrade Platform", version="0.1.0")
    for r in (auth.router, system.router, broker.router, strategies.builder, strategies.strategies, strategies.python, risk.router, backtesting.router, paper.router):
        app.include_router(r, prefix="/api/v1")
    return app


app = create_app()
