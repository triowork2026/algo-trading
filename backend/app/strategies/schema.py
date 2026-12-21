"""Normalized strategy configuration. The visual builder emits ONLY this JSON; no frontend code is executed."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.market_data.candles import TIMEFRAMES
from app.strategies.indicators import FIXED_INDICATORS, PERIOD_INDICATORS, PRICE_FIELDS

Timeframe = Literal["1m", "3m", "5m", "15m", "30m", "1h", "1d"]
Operator = Literal[">", "<", ">=", "<=", "==", "crosses_above", "crosses_below"]
MAX_CONDITIONS = 20


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IndicatorOperand(Strict):
    type: Literal["indicator"] = "indicator"
    name: Literal["open", "high", "low", "close", "volume", "ema", "sma", "rsi", "macd", "macd_signal", "macd_hist"]
    timeframe: Timeframe
    period: int | None = Field(default=None, ge=2, le=500)

    @model_validator(mode="after")
    def _period(self):
        if self.name in PERIOD_INDICATORS and self.period is None:
            raise ValueError(f"{self.name} requires a period")
        if self.name in PRICE_FIELDS + FIXED_INDICATORS and self.period is not None:
            raise ValueError(f"{self.name} does not take a period")
        return self


class ValueOperand(Strict):
    type: Literal["value"] = "value"
    value: float


Operand = Annotated[IndicatorOperand | ValueOperand, Field(discriminator="type")]


class Condition(Strict):
    left: Operand
    operator: Operator
    right: Operand

    @model_validator(mode="after")
    def _check(self):
        if isinstance(self.left, ValueOperand):
            raise ValueError("left side must be an indicator")
        if self.operator in ("crosses_above", "crosses_below") and isinstance(self.right, IndicatorOperand) \
                and self.right.timeframe != self.left.timeframe:
            raise ValueError("crossing conditions require both sides on the same timeframe")
        return self


class ConditionGroup(Strict):
    op: Literal["AND", "OR"] = "AND"
    conditions: list[Condition] = Field(min_length=1, max_length=MAX_CONDITIONS)


class PositionSizing(Strict):
    mode: Literal["fixed_qty", "capital_pct"]
    value: float = Field(gt=0)

    @model_validator(mode="after")
    def _range(self):
        if self.mode == "capital_pct" and self.value > 100:
            raise ValueError("capital_pct must be <= 100")
        if self.mode == "fixed_qty" and (self.value != int(self.value) or self.value < 1):
            raise ValueError("fixed_qty must be a whole number >= 1")
        return self


class StrategyConfig(Strict):
    """Cash-equity, long-only: entry => BUY, exit => SELL of an existing position."""
    kind: Literal["visual", "predefined", "python"] = "visual"
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=2000)
    exchange: Literal["NSE", "BSE"]
    symbol: str = Field(min_length=1, max_length=64, pattern=r"^[A-Z0-9&\-]+$")
    execution_mode: Literal["paper", "manual", "auto"] = "paper"  # live modes are gated by the compliance gate
    # `entry`/`exit` are required for visual/predefined; python strategies carry logic in source.
    entry: ConditionGroup | None = None
    exit: ConditionGroup | None = None
    python_timeframes: list[Timeframe] = Field(default_factory=list)
    stop_loss_pct: float | None = Field(default=None, gt=0, lt=100)
    target_pct: float | None = Field(default=None, gt=0, lt=1000)
    # Stepped trailing stop: the stop rises by this % of the entry price each time the price makes that much of a new high. Needs stop_loss_pct.
    trailing_stop_pct: float | None = Field(default=None, gt=0, lt=100)
    position_sizing: PositionSizing
    predefined: str | None = None

    @model_validator(mode="after")
    def _logic(self):
        if self.trailing_stop_pct is not None and self.stop_loss_pct is None:
            raise ValueError("trailing_stop_pct needs stop_loss_pct (the trailing stop starts from it)")
        if self.kind == "python":
            if not self.python_timeframes:
                raise ValueError("python strategies must declare python_timeframes")
        elif self.entry is None:
            raise ValueError("entry conditions are required")
        return self

    @property
    def timeframes(self) -> list[str]:
        tfs: set[str] = set(self.python_timeframes)
        for g in (self.entry, self.exit):
            for c in (g.conditions if g else []):
                for o in (c.left, c.right):
                    if isinstance(o, IndicatorOperand):
                        tfs.add(o.timeframe)
        return [t for t in TIMEFRAMES if t in tfs]


def validation_errors(raw: dict) -> list[dict]:
    """[] if valid, else a list of {loc, msg}."""
    from pydantic import ValidationError
    try:
        StrategyConfig.model_validate(raw)
        return []
    except ValidationError as e:
        return [{"loc": ".".join(str(x) for x in err["loc"]), "msg": err["msg"]} for err in e.errors()]
