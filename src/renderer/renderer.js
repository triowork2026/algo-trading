'use strict';
const $ = (id) => document.getElementById(id);
const fmt = (n) => n.toLocaleString(undefined, { style: 'currency', currency: 'USD' });
$('start').onclick = () => window.algo.start();
$('pause').onclick = () => window.algo.pause();
window.algo.onUpdate((s) => {
  $('equity').textContent = fmt(s.equity);
  $('cash').textContent = fmt(s.cash);
  $('pnl').textContent = fmt(s.pnl);
  $('pnl').className = s.pnl >= 0 ? 'pos' : 'neg';
  $('prices').innerHTML = '<tr><th>Symbol</th><th>Price</th><th>Position</th></tr>' +
    Object.entries(s.prices).map(([k, v]) => `<tr><td>${k}</td><td>${v}</td><td>${s.positions[k] || 0}</td></tr>`).join('');
  $('trades').innerHTML = '<tr><th>Time</th><th>Side</th><th>Symbol</th><th>Qty</th><th>Price</th></tr>' +
    s.trades.slice().reverse().map((t) => `<tr><td>${new Date(t.ts).toLocaleTimeString()}</td><td>${t.side}</td><td>${t.symbol}</td><td>${t.qty}</td><td>${t.price}</td></tr>`).join('');
});
