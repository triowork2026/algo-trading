# Software Requirements Specification — AlgoTrade Platform

## 1. Scope
Single-client web application for algorithmic trading of Indian equity cash (NSE/BSE): manual, automatic and paper modes; predefined, visual and restricted-Python strategies; backtesting; risk engine; broker-independent execution. No registration, no multi-tenancy.

## 2. Functional requirements (summary)
| ID | Area | Requirement |
|----|------|-------------|
| FR-1 | Auth | Single seeded user, Argon2, session cookie, rate-limited login |
| FR-2 | Broker | Adapter interface (authenticate, profile, funds, instruments, history, stream, orders, positions, holdings); mock + one real adapter |
| FR-3 | Market data | WS ticks, instrument sync, candles 1m–1d, stale-feed detection, session/holiday validation |
| FR-4 | Strategies | EMA crossover, RSI, MACD; visual JSON rules; sandboxed Python; immutable versions; signal traceability |
| FR-5 | Backtest | Event-driven, costs + slippage, no look-ahead, metrics + equity curve |
| FR-6 | Paper | Live data, simulated fills, separate storage |
| FR-7 | Risk | Limits, kill switch, backend-enforced, independent of strategy engine |
| FR-8 | Execution | Manual approval flow; auto flow behind gates; idempotency; reconciliation; no blind retry |
| FR-9 | UI | 19 pages; tables with search/sort/pagination; dark/light; live WS updates; demo data labelled |
| FR-10 | Audit | Audit log for all sensitive actions; retained |

## 3. Non-functional
Security (encryption at rest, no secrets in logs/frontend), reliability (restart policies, health checks, reconciliation), observability (structured logs), deployability (Docker Compose on Ubuntu 24.04, 4 vCPU/8 GB), budget ≤ ₹1.5 lakh (MVP).

## 4. Out of scope (MVP)
F&O, multiple brokers live, multi-user, mobile app, exchange approval claims.

## 5. Constraints
Live trading disabled by default; requires compliance gate (see COMPLIANCE.md).
