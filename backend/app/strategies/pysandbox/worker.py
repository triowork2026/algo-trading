"""Sandbox worker. Run ONLY as a subprocess via runner.py: python -I worker.py
stdin: JSON {source, frames, memory_mb, cpu_s}; stdout: one JSON line {ok, action|error, network_isolated}."""
import io
import json
import math
import os
import sys

BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, BACKEND_ROOT)

import pandas as pd  # noqa: E402  (imported BEFORE limits are applied)

from app.strategies import indicators  # noqa: E402
from app.strategies.pysandbox.validator import ENTRY_CLASS, ENTRY_METHOD, validate_source  # noqa: E402

_out = sys.stdout
_real_stdin = sys.stdin


def _emit(obj: dict) -> None:
    _out.write(json.dumps(obj) + "\n")
    _out.flush()
    os._exit(0)


def _vm_size() -> int:
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmSize:"):
                return int(line.split()[1]) * 1024
    return 0


def _isolate(memory_mb: int, cpu_s: int) -> bool:
    import resource
    net = False
    try:  # best effort: private network namespace => no network at all
        os.unshare(os.CLONE_NEWUSER | os.CLONE_NEWNET)
        net = True
    except (AttributeError, OSError):
        pass
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
    limit = _vm_size() + memory_mb * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (16, 16))
    resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    return net


class MD:
    """The only object user code receives. Approved read-only market data + indicators."""
    __slots__ = ("_f", "_c")

    def __init__(self, frames):
        self._f = frames
        self._c = {}

    def _series(self, name, tf, period=None):
        if tf not in self._f:
            raise ValueError(f"timeframe {tf!r} is not declared by this strategy")
        key = (name, tf, period)
        if key not in self._c:
            self._c[key] = indicators.compute(name, self._f[tf], period)
        return self._c[key]

    def _at(self, name, tf, period, shift):
        s = self._series(name, tf, period)
        if not isinstance(shift, int) or shift < 0 or shift >= len(s):
            return math.nan
        v = float(s.iloc[-1 - shift])
        return v

    def close(self, tf, shift=0): return self._at("close", tf, None, shift)
    def open(self, tf, shift=0): return self._at("open", tf, None, shift)
    def high(self, tf, shift=0): return self._at("high", tf, None, shift)
    def low(self, tf, shift=0): return self._at("low", tf, None, shift)
    def volume(self, tf, shift=0): return self._at("volume", tf, None, shift)

    def ema(self, period, tf, shift=0): return self._at("ema", tf, self._p(period), shift)
    def sma(self, period, tf, shift=0): return self._at("sma", tf, self._p(period), shift)
    def rsi(self, period, tf, shift=0): return self._at("rsi", tf, self._p(period), shift)
    def macd(self, tf, shift=0): return self._at("macd", tf, None, shift)
    def macd_signal(self, tf, shift=0): return self._at("macd_signal", tf, None, shift)
    def macd_hist(self, tf, shift=0): return self._at("macd_hist", tf, None, shift)

    @staticmethod
    def _p(period):
        if not isinstance(period, int) or not 2 <= period <= 500:
            raise ValueError("period must be an integer between 2 and 500")
        return period


SAFE_BUILTINS = {n: __builtins__[n] if isinstance(__builtins__, dict) else getattr(__builtins__, n) for n in (
    "abs", "min", "max", "round", "sum", "len", "range", "float", "int", "bool", "str", "enumerate", "zip",
    "sorted", "all", "any", "list", "dict", "tuple", "set", "reversed", "map", "filter", "divmod", "pow",
    "True", "False", "None", "ValueError", "Exception", "TypeError", "ZeroDivisionError", "__build_class__")}


def main() -> None:
    req = json.loads(_real_stdin.read())
    sys.stdin = io.StringIO()
    sys.stdout = io.StringIO()  # user code can't corrupt the protocol channel
    issues = validate_source(req["source"])
    if issues:
        _emit({"ok": False, "error": "; ".join(f"line {i.line}: {i.msg}" for i in issues)})
    frames = {tf: pd.DataFrame(d["data"], index=pd.to_datetime(d["index"], format="ISO8601"))
              for tf, d in req["frames"].items()}
    net = _isolate(int(req["memory_mb"]), int(req["cpu_s"]))
    try:
        g = {"__builtins__": SAFE_BUILTINS, "__name__": "strategy"}
        exec(compile(req["source"], "<strategy>", "exec"), g)  # noqa: S102 - sandboxed subprocess
        action = getattr(g[ENTRY_CLASS](), ENTRY_METHOD)(MD(frames))
        if action not in ("BUY", "SELL", "HOLD"):
            _emit({"ok": False, "error": f"generate_signal must return 'BUY', 'SELL' or 'HOLD' (got {action!r})"})
        _emit({"ok": True, "action": action, "network_isolated": net})
    except MemoryError:
        _emit({"ok": False, "error": "memory limit exceeded"})
    except BaseException as e:  # noqa: BLE001
        _emit({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})


main()
