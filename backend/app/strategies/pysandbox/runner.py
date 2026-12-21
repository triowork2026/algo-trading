"""Run user Python strategies in an isolated subprocess (never exec() in the API process)."""
import json
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.strategies.evaluator import MarketData, SignalResult
from app.strategies.pysandbox.validator import Issue, validate_source

WORKER = Path(__file__).with_name("worker.py")


class SandboxError(Exception):
    pass


@dataclass
class PyResult:
    action: str  # BUY | SELL | HOLD
    network_isolated: bool


def _serialize(md: MarketData, timeframes: list[str]) -> dict:
    out = {}
    for tf in timeframes:
        df = md.frames.get(tf)
        if df is None or df.empty:
            out[tf] = {"index": [], "data": {k: [] for k in ("open", "high", "low", "close", "volume")}}
        else:
            out[tf] = {"index": [i.isoformat() for i in df.index],
                       "data": {k: df[k].tolist() for k in ("open", "high", "low", "close", "volume")}}
    return out


def run_python_strategy(source: str, md: MarketData, timeframes: list[str], *, wall_timeout_s: float = 10.0,
                        cpu_s: int = 5, memory_mb: int = 256) -> PyResult:
    issues = validate_source(source)
    if issues:
        raise SandboxError("; ".join(f"line {i.line}: {i.msg}" for i in issues))
    payload = json.dumps({"source": source, "frames": _serialize(md, timeframes),
                          "memory_mb": memory_mb, "cpu_s": cpu_s})
    with tempfile.TemporaryDirectory() as cwd:
        try:
            p = subprocess.run([sys.executable, "-I", str(WORKER)], input=payload, capture_output=True,
                               text=True, timeout=wall_timeout_s, cwd=cwd,
                               env={"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"})
        except subprocess.TimeoutExpired:
            raise SandboxError("execution timeout") from None
    if p.returncode != 0 and not p.stdout.strip():
        raise SandboxError("strategy process was terminated (resource limit exceeded or crashed)")
    try:
        res = json.loads(p.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        raise SandboxError("strategy produced no valid result") from None
    if not res.get("ok"):
        raise SandboxError(res.get("error", "unknown error"))
    return PyResult(res["action"], bool(res.get("network_isolated")))


def evaluate_python(source: str, md: MarketData, timeframes: list[str], in_position: bool, **kw) -> SignalResult:
    """Same output contract as the visual evaluator. Long-only: BUY only when flat, SELL only when holding.
    The result then goes through the same dedupe/risk/execution path as any other signal."""
    refs = {tf: md.last_start(tf).isoformat() for tf in timeframes if md.last_start(tf)}
    r = run_python_strategy(source, md, timeframes, **kw)
    if r.action == "BUY" and not in_position:
        return SignalResult("BUY", ["python strategy returned BUY"], refs)
    if r.action == "SELL" and in_position:
        return SignalResult("SELL", ["python strategy returned SELL"], refs)
    return SignalResult(None, [f"python strategy returned {r.action} (in_position={in_position})"], refs)
