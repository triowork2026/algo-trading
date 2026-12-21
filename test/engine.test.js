'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { SmaCrossStrategy } = require('../src/engine/strategy');
const { PaperBroker } = require('../src/engine/broker');
const { TradingEngine } = require('../src/engine/engine');
const { SimulatedFeed } = require('../src/engine/feed');

test('strategy emits BUY on upward cross and SELL on downward cross', () => {
  const s = new SmaCrossStrategy({ fast: 2, slow: 4 });
  const sig = [10, 10, 10, 10, 9, 8, 12, 14, 16, 6, 4, 2].map((p) => s.onTick({ symbol: 'X', price: p }));
  assert.ok(sig.includes('BUY'));
  assert.ok(sig.includes('SELL'));
});
test('strategy rejects invalid windows', () => assert.throws(() => new SmaCrossStrategy({ fast: 5, slow: 5 })));
test('broker buys, sells, blocks shorting and overspend', () => {
  const b = new PaperBroker({ cash: 1000, orderSize: 10 });
  assert.strictEqual(b.submit('X', 'SELL', 10), null);
  assert.ok(b.submit('X', 'BUY', 50));
  assert.strictEqual(b.cash, 500);
  assert.strictEqual(b.submit('X', 'BUY', 100), null);
  b.mark('X', 60);
  assert.strictEqual(b.equity(), 1100);
  assert.ok(b.submit('X', 'SELL', 60));
  assert.strictEqual(b.positions.X, 0);
});
test('engine trades on signals and publishes updates', () => {
  const feed = new SimulatedFeed({ symbols: { X: 100 } });
  const e = new TradingEngine({ feed, strategy: new SmaCrossStrategy({ fast: 2, slow: 4 }), broker: new PaperBroker() });
  let updates = 0; e.on('update', () => updates++);
  e.running = true;
  [10, 10, 10, 10, 9, 8, 12, 14, 16].forEach((p) => feed.emit('tick', { symbol: 'X', price: p }));
  assert.strictEqual(updates, 9);
  assert.ok(e.broker.trades.length >= 1);
});
