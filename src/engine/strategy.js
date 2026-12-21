'use strict';

/** SMA crossover: BUY when fast crosses above slow, SELL when below. */
class SmaCrossStrategy {
  constructor({ fast = 5, slow = 20 } = {}) {
    if (fast >= slow) throw new Error('fast must be < slow');
    this.fast = fast; this.slow = slow;
    this.history = new Map();
    this.prevDiff = new Map();
  }
  static sma(arr, n) { return arr.slice(-n).reduce((a, b) => a + b, 0) / n; }
  onTick({ symbol, price }) {
    const h = this.history.get(symbol) || [];
    h.push(price);
    if (h.length > this.slow) h.shift();
    this.history.set(symbol, h);
    if (h.length < this.slow) return null;
    const diff = SmaCrossStrategy.sma(h, this.fast) - SmaCrossStrategy.sma(h, this.slow);
    const prev = this.prevDiff.get(symbol);
    this.prevDiff.set(symbol, diff);
    if (prev === undefined) return null;
    if (prev <= 0 && diff > 0) return 'BUY';
    if (prev >= 0 && diff < 0) return 'SELL';
    return null;
  }
}
module.exports = { SmaCrossStrategy };
