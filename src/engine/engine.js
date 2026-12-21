'use strict';
const { EventEmitter } = require('node:events');
const { SimulatedFeed } = require('./feed');
const { SmaCrossStrategy } = require('./strategy');
const { PaperBroker } = require('./broker');

class TradingEngine extends EventEmitter {
  constructor({ feed = new SimulatedFeed(), strategy = new SmaCrossStrategy(), broker = new PaperBroker() } = {}) {
    super();
    Object.assign(this, { feed, strategy, broker });
    this.running = false;
    this.feed.on('tick', (t) => this.onTick(t));
  }
  onTick(tick) {
    this.broker.mark(tick.symbol, tick.price);
    const signal = this.running ? this.strategy.onTick(tick) : null;
    if (signal) {
      const trade = this.broker.submit(tick.symbol, signal, tick.price);
      if (trade) this.emit('trade', trade);
    }
    this.emit('update', this.broker.snapshot());
  }
  start() { this.running = true; this.feed.start(); }
  pause() { this.running = false; }
  stop() { this.running = false; this.feed.stop(); }
}
module.exports = { TradingEngine };
