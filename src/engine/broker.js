'use strict';

/** Paper broker: simulated fills at last price. No real orders are ever sent. */
class PaperBroker {
  constructor({ cash = 100000, orderSize = 10 } = {}) {
    this.cash = cash; this.startCash = cash; this.orderSize = orderSize;
    this.positions = {}; this.last = {}; this.trades = [];
  }
  mark(symbol, price) { this.last[symbol] = price; }
  submit(symbol, side, price) {
    const qty = this.orderSize;
    const held = this.positions[symbol] || 0;
    if (side === 'BUY') {
      if (this.cash < qty * price) return null;
      this.cash -= qty * price; this.positions[symbol] = held + qty;
    } else {
      if (held < qty) return null;           // no shorting
      this.cash += qty * price; this.positions[symbol] = held - qty;
    }
    const t = { symbol, side, qty, price, ts: Date.now() };
    this.trades.push(t);
    return t;
  }
  equity() {
    return this.cash + Object.entries(this.positions)
      .reduce((s, [sym, q]) => s + q * (this.last[sym] || 0), 0);
  }
  snapshot() {
    return { cash: this.cash, equity: this.equity(), pnl: this.equity() - this.startCash,
      positions: { ...this.positions }, prices: { ...this.last }, trades: this.trades.slice(-50) };
  }
}
module.exports = { PaperBroker };
