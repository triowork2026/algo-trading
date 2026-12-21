'use strict';
const { EventEmitter } = require('node:events');

/** Simulated realtime tick feed (geometric random walk). Swap for a real API feed. */
class SimulatedFeed extends EventEmitter {
  constructor({ symbols = { AAPL: 190, MSFT: 420, TSLA: 250 }, intervalMs = 500, rng = Math.random } = {}) {
    super();
    this.prices = { ...symbols };
    this.intervalMs = intervalMs;
    this.rng = rng;
    this.timer = null;
  }
  tick() {
    for (const s of Object.keys(this.prices)) {
      const shock = (this.rng() - 0.5) * 0.006;
      this.prices[s] = Math.max(0.01, +(this.prices[s] * (1 + shock)).toFixed(2));
      this.emit('tick', { symbol: s, price: this.prices[s], ts: Date.now() });
    }
  }
  start() { if (!this.timer) this.timer = setInterval(() => this.tick(), this.intervalMs); }
  stop() { clearInterval(this.timer); this.timer = null; }
}
module.exports = { SimulatedFeed };
