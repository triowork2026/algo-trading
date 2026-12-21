import time
from datetime import datetime, timedelta
from decimal import Decimal

import numpy as np
import pytest

from app.brokers.base import RawCandle
from app.market_data.sessions import IST, MarketCalendar
from app.strategies.evaluator import build_market_data
from app.strategies.pysandbox.runner import SandboxError, evaluate_python, run_python_strategy
from app.strategies.pysandbox.validator import validate_source

GOOD = '''
class TradingStrategy:
    def generate_signal(self, market_data):
        ema_fast = market_data.ema(9, "5m")
        ema_slow = market_data.ema(21, "5m")
        rsi = market_data.rsi(14, "5m")
        if ema_fast > ema_slow and rsi > 50:
            return "BUY"
        return "HOLD"
'''


def md_up(n=200, up=True):
    start = datetime(2026, 1, 5, 9, 15, tzinfo=IST)
    closes = np.linspace(100, 150, n) if up else np.linspace(150, 100, n)
    raw = [RawCandle(start + timedelta(minutes=i), Decimal(str(c)), Decimal(str(c + .1)), Decimal(str(c - .1)),
                     Decimal(str(c)), 100) for i, c in enumerate(closes)]
    return build_market_data(raw, ["5m"], start + timedelta(minutes=n), MarketCalendar())


def test_valid_strategy_runs_and_is_network_status_reported():
    assert validate_source(GOOD) == []
    r = run_python_strategy(GOOD, md_up(), ["5m"])
    assert r.action == "BUY"
    assert run_python_strategy(GOOD, md_up(up=False), ["5m"]).action == "HOLD"


def test_evaluate_python_long_only_semantics():
    assert evaluate_python(GOOD, md_up(), ["5m"], in_position=False).action == "BUY"
    assert evaluate_python(GOOD, md_up(), ["5m"], in_position=True).action is None


def strat(body: str) -> str:
    return "class TradingStrategy:\n    def generate_signal(self, market_data):\n" + \
        "".join("        " + l + "\n" for l in body.strip().splitlines())


@pytest.mark.parametrize("src", [
    "import os\n" + GOOD,
    "from os import system\n" + GOOD,
    strat("return open('/etc/passwd').read()"),
    strat("return eval('1')"),
    strat("exec('x=1')\nreturn 'HOLD'"),
    strat("return getattr(market_data, 'ema')"),
    strat("x = ().__class__.__bases__\nreturn 'HOLD'"),
    strat("return '{0.__class__}'.format(market_data)"),
    strat("g = (i for i in range(3))\nreturn g.gi_frame"),
    strat("return __import__('os')"),
    strat("return market_data._f"),
    strat("print('x')\nreturn 'HOLD'"),
    strat("return type(market_data)"),
    "x = 1\nclass TradingStrategy:\n    def generate_signal(self, market_data, extra):\n        return 'HOLD'\n",
    "class Other:\n    pass\n",
    "class TradingStrategy(object):\n    def generate_signal(self, market_data):\n        return 'HOLD'\n",
    "import sys\nclass TradingStrategy:\n    pass\n",
    "def evil():\n    pass\n" + GOOD,
    "class TradingStrategy:\n    def generate_signal(self, market_data:\n",
    strat("with market_data as m:\n    pass\nreturn 'HOLD'"),
])
def test_forbidden_source_rejected(src):
    assert validate_source(src), src


def test_runtime_errors_and_bad_return_are_contained():
    with pytest.raises(SandboxError, match="BUY"):
        run_python_strategy(strat("return 'MAYBE'"), md_up(), ["5m"])
    with pytest.raises(SandboxError, match="not declared"):
        run_python_strategy(strat("return 'BUY' if market_data.ema(9, '1h') > 1 else 'HOLD'"), md_up(), ["5m"])
    with pytest.raises(SandboxError, match="ZeroDivisionError"):
        run_python_strategy(strat("return 1/0"), md_up(), ["5m"])
    with pytest.raises(SandboxError):  # NameError: no builtins like open
        run_python_strategy(strat("return str(len(globals_missing))"), md_up(), ["5m"])


def test_infinite_loop_times_out_and_is_killed():
    t = time.time()
    with pytest.raises(SandboxError):
        run_python_strategy(strat("while True:\n    pass\nreturn 'HOLD'"), md_up(), ["5m"],
                            wall_timeout_s=3, cpu_s=2)
    assert time.time() - t < 6


def test_memory_bomb_is_stopped():
    with pytest.raises(SandboxError):
        run_python_strategy(strat("x = [0] * (10 ** 9)\nreturn 'HOLD'"), md_up(), ["5m"], memory_mb=128)


def test_main_process_unaffected_and_no_file_writes(tmp_path):
    # even if validation were bypassed, builtins have no open(); verify via runner path only.
    with pytest.raises(SandboxError):
        run_python_strategy(strat("f = open('/tmp/pwned', 'w')\nreturn 'HOLD'"), md_up(), ["5m"])
    import os
    assert not os.path.exists("/tmp/pwned")
